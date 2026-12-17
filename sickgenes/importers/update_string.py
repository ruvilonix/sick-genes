"""
Imports STRING interactions between the genes that have findings, using
STRING's API (https://string-db.org/help/api/).

Only genes with findings are looked up, so this takes a few seconds and a few
API calls rather than downloading STRING's 13 million human interactions.
Run it again after adding studies to bring new genes into the network.
"""
from dataclasses import dataclass, field

import requests
from django.core.management.base import CommandError
from django.db import transaction
from django.utils import timezone

from sickgenes.models import GeneFinding, HgncGene, StringImport, StringInteraction

API_URL = 'https://string-db.org/api/json'
HUMAN = 9606
# STRING's "medium confidence". The network page filters higher from these.
MIN_SCORE = 400
# STRING asks for no more than 2,000 identifiers in one ID lookup
ID_BATCH_SIZE = 2000
TIMEOUT = 300


@dataclass
class StringImportResult:
    gene_count: int = 0
    mapped_count: int = 0
    interaction_count: int = 0
    string_version: str = ''
    unmapped_symbols: list = field(default_factory=list)

    def report_lines(self):
        lines = [
            f'STRING {self.string_version}: {self.mapped_count} of {self.gene_count} genes with findings '
            f'have a STRING protein; {self.interaction_count} interactions with a score of {MIN_SCORE} or more.'
        ]
        if self.unmapped_symbols:
            lines.append(f'Not in STRING ({len(self.unmapped_symbols)}): {", ".join(self.unmapped_symbols)}')
        return lines


def call_api(method, params):
    """POSTs to a STRING API method and returns the parsed JSON."""
    try:
        response = requests.post(f'{API_URL}/{method}', data=params, timeout=TIMEOUT)
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError) as error:
        raise CommandError(f'STRING API request "{method}" failed: {error}')


def string_ids_for(identifiers):
    """
    Maps each identifier to its best STRING protein ID, for those STRING knows.

    STRING returns each protein once per request, so when two identifiers in a
    batch map to the same protein (e.g. AKAP2 and PALM2, both PALM2AKAP2), only
    one of them gets it. The protein is still in the network, under that gene.
    """
    mapping = {}
    for start in range(0, len(identifiers), ID_BATCH_SIZE):
        batch = identifiers[start:start + ID_BATCH_SIZE]
        rows = call_api('get_string_ids', {
            'identifiers': '\r'.join(batch),
            'species': HUMAN,
            'limit': 1,
            'echo_query': 1,
        })
        for row in rows:
            mapping.setdefault(row['queryItem'], row['stringId'])
    return mapping


def update_string_data(stdout=None):
    """
    Replaces the stored interactions with STRING's current ones between genes
    that have findings. Returns a StringImportResult.
    """
    result = StringImportResult()

    gene_ids = GeneFinding.objects.values('hgnc_gene_id')
    genes = list(HgncGene.objects.filter(id__in=gene_ids).only('id', 'symbol', 'ensembl_gene_id'))
    result.gene_count = len(genes)

    version_info = call_api('version', {})
    result.string_version = version_info[0]['string_version'] if version_info else ''

    # Ensembl gene IDs are unambiguous, so look those up first; symbols only
    # for genes whose Ensembl ID STRING doesn't know (or that have none)
    by_ensembl = string_ids_for([gene.ensembl_gene_id for gene in genes if gene.ensembl_gene_id])
    gene_string_ids = {gene.id: by_ensembl.get(gene.ensembl_gene_id) for gene in genes}
    by_symbol = string_ids_for([gene.symbol for gene in genes if not gene_string_ids[gene.id]])
    for gene in genes:
        gene_string_ids[gene.id] = gene_string_ids[gene.id] or by_symbol.get(gene.symbol)

    # One protein can stand for more than one gene (e.g. readthrough genes)
    genes_for_protein = {}
    for gene_id, string_id in gene_string_ids.items():
        if string_id:
            genes_for_protein.setdefault(string_id, []).append(gene_id)
    result.mapped_count = sum(len(ids) for ids in genes_for_protein.values())
    result.unmapped_symbols = sorted(gene.symbol for gene in genes if not gene_string_ids[gene.id])

    if stdout:
        stdout.write(f'Found {len(genes_for_protein)} STRING proteins for {result.mapped_count} genes; '
                     'fetching their interactions...')

    rows = []
    if genes_for_protein:
        rows = call_api('network', {
            'identifiers': '\r'.join(sorted(genes_for_protein)),
            'species': HUMAN,
            'required_score': MIN_SCORE,
        })

    # Each pair once, lower gene ID first, keeping the highest score
    scores = {}
    for row in rows:
        score = round(row['score'] * 1000)
        for gene_a in genes_for_protein.get(row['stringId_A'], []):
            for gene_b in genes_for_protein.get(row['stringId_B'], []):
                if gene_a == gene_b:
                    continue
                pair = (min(gene_a, gene_b), max(gene_a, gene_b))
                scores[pair] = max(score, scores.get(pair, 0))
    result.interaction_count = len(scores)

    with transaction.atomic():
        StringInteraction.objects.all().delete()
        StringInteraction.objects.bulk_create(
            [StringInteraction(gene_a_id=a, gene_b_id=b, score=score) for (a, b), score in scores.items()],
            batch_size=5000,
        )
        string_import = StringImport.get_solo()
        string_import.string_version = result.string_version
        string_import.imported_at = timezone.now()
        string_import.unmapped_symbols = result.unmapped_symbols
        string_import.save()

    return result

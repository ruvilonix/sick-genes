from io import StringIO
from unittest.mock import patch

import requests
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.urls import reverse

from sickgenes.importers import update_string
from sickgenes.models import (
    Disease, GeneFinding, HgncGene, StringImport, StringInteraction, Study, StudyCohort,
)


def add_finding(study, gene, disease=None):
    cohort = StudyCohort.objects.create(study=study)
    if disease:
        cohort.disease_tags.add(disease)
    GeneFinding.objects.create(study_cohort=cohort, hgnc_gene=gene)


class FakeStringApi:
    """
    Answers STRING API calls from small tables, recording each call.
    ids maps identifiers (Ensembl IDs or symbols) to STRING protein IDs;
    network lists (protein, protein, score) rows.
    """
    def __init__(self, ids, network):
        self.ids = ids
        self.network = network
        self.calls = []

    def __call__(self, method, params):
        self.calls.append((method, params))
        if method == 'version':
            return [{'string_version': '12.5'}]
        identifiers = params['identifiers'].split('\r')
        if method == 'get_string_ids':
            # Like STRING, each protein comes back only once per request
            rows, seen = [], set()
            for identifier in identifiers:
                protein = self.ids.get(identifier)
                if protein and protein not in seen:
                    seen.add(protein)
                    rows.append({'queryItem': identifier, 'stringId': protein})
            return rows
        if method == 'network':
            return [
                {'stringId_A': a, 'stringId_B': b, 'score': score / 1000}
                for a, b, score in self.network
                if a in identifiers and b in identifiers and score >= params['required_score']
            ]
        raise AssertionError(f'Unexpected method {method}')


class UpdateStringDataTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.il6 = HgncGene.objects.create(hgnc_id=6018, symbol='IL6', ensembl_gene_id='ENSG6')
        cls.tnf = HgncGene.objects.create(hgnc_id=11892, symbol='TNF', ensembl_gene_id='ENSGT')
        # No Ensembl ID, so it is looked up by symbol
        cls.il1b = HgncGene.objects.create(hgnc_id=5992, symbol='IL1B')
        cls.mir21 = HgncGene.objects.create(hgnc_id=31586, symbol='MIR21', ensembl_gene_id='ENSGM')
        # No findings, so never looked up
        cls.ttn = HgncGene.objects.create(hgnc_id=12403, symbol='TTN', ensembl_gene_id='ENSGTTN')

        study = Study.objects.create(title='A study')
        for gene in [cls.il6, cls.tnf, cls.il1b, cls.mir21]:
            add_finding(study, gene)

    def run_import(self, ids, network):
        api = FakeStringApi(ids, network)
        with patch.object(update_string, 'call_api', api):
            result = update_string.update_string_data()
        return result, api

    def test_stores_each_pair_once_with_lower_gene_id_first(self):
        result, _ = self.run_import(
            ids={'ENSG6': 'P_IL6', 'ENSGT': 'P_TNF', 'IL1B': 'P_IL1B', 'ENSGTTN': 'P_TTN'},
            network=[('P_TNF', 'P_IL6', 995), ('P_IL6', 'P_TNF', 990), ('P_IL1B', 'P_IL6', 450)],
        )
        pairs = set(StringInteraction.objects.values_list('gene_a__symbol', 'gene_b__symbol', 'score'))
        low, high = sorted([self.il6, self.tnf], key=lambda gene: gene.id)
        self.assertIn((low.symbol, high.symbol, 995), pairs)
        self.assertEqual(len(pairs), 2)
        self.assertEqual(result.interaction_count, 2)
        self.assertEqual(result.mapped_count, 3)

    def test_looks_up_symbols_only_for_genes_not_found_by_ensembl_id(self):
        _, api = self.run_import(ids={'ENSG6': 'P_IL6', 'ENSGT': 'P_TNF', 'IL1B': 'P_IL1B'}, network=[])
        lookups = [params['identifiers'].split('\r') for method, params in api.calls if method == 'get_string_ids']
        self.assertEqual(sorted(lookups[0]), ['ENSG6', 'ENSGM', 'ENSGT'])
        self.assertEqual(sorted(lookups[1]), ['IL1B', 'MIR21'])

    def test_records_version_and_genes_without_a_protein(self):
        self.run_import(ids={'ENSG6': 'P_IL6'}, network=[])
        string_import = StringImport.get_solo()
        self.assertEqual(string_import.string_version, '12.5')
        self.assertIsNotNone(string_import.imported_at)
        self.assertEqual(string_import.unmapped_symbols, ['IL1B', 'MIR21', 'TNF'])

    def test_replaces_the_previous_interactions(self):
        StringInteraction.objects.create(gene_a=self.il6, gene_b=self.ttn, score=999)
        self.run_import(ids={}, network=[])
        self.assertFalse(StringInteraction.objects.exists())

    def test_api_errors_become_command_errors(self):
        with patch.object(update_string.requests, 'post', side_effect=requests.ConnectionError('offline')):
            with self.assertRaisesMessage(CommandError, 'offline'):
                update_string.update_string_data()

    def test_command_reports_the_import(self):
        api = FakeStringApi({'ENSG6': 'P_IL6', 'ENSGT': 'P_TNF'}, [('P_IL6', 'P_TNF', 900)])
        stdout = StringIO()
        with patch.object(update_string, 'call_api', api):
            call_command('import_molecule_data', 'string', stdout=stdout)
        self.assertIn('2 of 4 genes with findings', stdout.getvalue())
        self.assertIn('Not in STRING (2): IL1B, MIR21', stdout.getvalue())


class GeneNetworkDataTests(TestCase):
    url = reverse('sickgenes:gene_network_data')

    @classmethod
    def setUpTestData(cls):
        cls.disease = Disease.objects.create(name='ME/CFS')
        cls.genes = {
            symbol: HgncGene.objects.create(hgnc_id=number, symbol=symbol, name=f'{symbol} name')
            for number, symbol in enumerate(['IL6', 'TNF', 'IL1B', 'CRP', 'HIDDEN'], start=1)
        }
        studies = [Study.objects.create(title=f'Study {number}') for number in range(3)]
        hidden_study = Study.objects.create(title='Unfinished', not_finished=True)

        # IL6 in three studies, TNF in two (one with the phenotype), IL1B and CRP in one
        for study in studies:
            add_finding(study, cls.genes['IL6'], cls.disease)
        add_finding(studies[0], cls.genes['TNF'], cls.disease)
        add_finding(studies[1], cls.genes['TNF'])
        add_finding(studies[2], cls.genes['IL1B'])
        add_finding(studies[2], cls.genes['CRP'], cls.disease)
        add_finding(hidden_study, cls.genes['HIDDEN'])

        def link(a, b, score):
            a, b = sorted([cls.genes[a], cls.genes[b]], key=lambda gene: gene.id)
            StringInteraction.objects.create(gene_a=a, gene_b=b, score=score)
        link('IL6', 'TNF', 995)
        link('IL6', 'IL1B', 750)
        link('TNF', 'CRP', 500)
        link('IL6', 'HIDDEN', 999)

    def get(self, **params):
        response = self.client.get(self.url, params)
        self.assertEqual(response.status_code, 200)
        return response.json()

    def named_interactions(self, data):
        """The interactions as ('IL6 TNF', score), the two symbols in alphabetical order."""
        symbols = [gene[0] for gene in data['genes']]
        return {(' '.join(sorted([symbols[a], symbols[b]])), score) for a, b, score in data['interactions']}

    def test_defaults_to_genes_in_two_studies_and_high_confidence(self):
        data = self.get()
        self.assertEqual(data['genes'], [['IL6', 'IL6 name', 3], ['TNF', 'TNF name', 2]])
        self.assertEqual(self.named_interactions(data), {('IL6 TNF', 995)})

    def test_min_studies_and_min_score(self):
        data = self.get(min_studies=1, min_score=400)
        self.assertEqual([gene[0] for gene in data['genes']], ['CRP', 'IL1B', 'IL6', 'TNF'])
        self.assertEqual(self.named_interactions(data), {('IL6 TNF', 995), ('IL1B IL6', 750), ('CRP TNF', 500)})

    def test_highest_confidence_only(self):
        data = self.get(min_studies=1, min_score=900)
        self.assertEqual(len(data['interactions']), 1)

    def test_phenotype_counts_only_its_studies(self):
        data = self.get(min_studies=1, phenotype=self.disease.id)
        self.assertEqual(data['genes'], [['CRP', 'CRP name', 1], ['IL6', 'IL6 name', 3], ['TNF', 'TNF name', 1]])

    def test_unpublished_studies_are_left_out(self):
        data = self.get(min_studies=1, min_score=400)
        self.assertNotIn('HIDDEN', [gene[0] for gene in data['genes']])

    def test_invalid_filters_are_rejected(self):
        for params in [{'min_score': 5}, {'min_studies': 0}, {'min_studies': 'x'}, {'phenotype': 9999}]:
            response = self.client.get(self.url, params)
            self.assertEqual(response.status_code, 400, params)


class GeneNetworkPageTests(TestCase):
    def test_page_shows_filters_and_import_status(self):
        response = self.client.get(reverse('sickgenes:gene_network'), {'gene': 'IL6', 'min_studies': 3})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-selected="IL6"')
        self.assertContains(response, 'value="3"')
        self.assertContains(response, 'No interactions have been imported yet')
        self.assertContains(response, 'sickgenes/vendor/sigma-4.1.1.min.js')

    def test_gene_page_links_to_the_network(self):
        gene = HgncGene.objects.create(hgnc_id=6018, symbol='IL6')
        add_finding(Study.objects.create(title='A study'), gene)
        response = self.client.get(gene.get_absolute_url())
        self.assertContains(response, reverse('sickgenes:gene_network') + '?min_studies=1&amp;gene=IL6')

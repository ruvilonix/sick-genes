from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import render

from sickgenes.forms import NetworkFilterForm
from sickgenes.models import GeneFinding, HgncGene, Study, StringImport, StringInteraction
from .views import gene_study_count


def gene_network(request):
    """
    The STRING network of genes with findings. The page fetches the graph
    from gene_network_data, with the same query string, and draws it.
    """
    form = NetworkFilterForm(request.GET)
    form.is_valid()
    context = {
        'form': form,
        'string_import': StringImport.get_solo(),
        # ?gene=IL6 selects that gene once the graph is drawn
        'selected_gene': request.GET.get('gene', ''),
    }
    return render(request, 'sickgenes/gene_network.html', context)


def gene_network_data(request):
    """
    The network as JSON, for the filters in the query string (see NetworkFilterForm):

        {"genes": [[symbol, name, study count], ...],
         "interactions": [[gene index, gene index, score], ...]}

    Genes are those found in at least min_studies published studies (with the
    phenotype, if one is chosen); interactions are those between them with a
    STRING score of at least min_score. Lists rather than objects keep the
    response small: all genes with findings come to a few hundred KB.
    """
    form = NetworkFilterForm(request.GET)
    if not form.is_valid():
        return JsonResponse({'errors': form.errors}, status=400)
    filters = form.cleaned_data

    phenotype_filter = Q()
    findings = GeneFinding.objects.filter(study_cohort__study__in=Study.objects.published())
    if filters['phenotype']:
        phenotype_filter = Q(genefinding__study_cohort__disease_tags=filters['phenotype'])
        findings = findings.filter(study_cohort__disease_tags=filters['phenotype'])

    genes = list(
        HgncGene.objects.filter(id__in=findings.values('hgnc_gene_id'))
        .annotate(study_count=gene_study_count(phenotype_filter))
        .filter(study_count__gte=filters['min_studies'])
        .order_by('symbol')
        .values_list('id', 'symbol', 'name', 'study_count')
    )
    index = {gene_id: position for position, (gene_id, *_) in enumerate(genes)}

    # Only genes with findings have interactions stored (tens of thousands),
    # so filtering to the chosen genes here avoids a long IN list in the query
    interactions = StringInteraction.objects.filter(score__gte=filters['min_score']).values_list(
        'gene_a_id', 'gene_b_id', 'score'
    )

    return JsonResponse({
        'genes': [[symbol, name or '', study_count] for _, symbol, name, study_count in genes],
        'interactions': [
            [index[a], index[b], score] for a, b, score in interactions.iterator()
            if a in index and b in index
        ],
    })

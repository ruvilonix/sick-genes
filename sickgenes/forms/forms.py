from django import forms
from sickgenes.models import Study, StudyCohort, Disease
import datetime
from django.db.models import Count, Q

class StudyForm(forms.ModelForm):
    class Meta:
        model = Study
        fields = ['doi', 'pmid', 'title', 'authors', 'publication_year', 'publication_month', 'publication_day', 'journal_titles', 'publisher_url', 's4me_url', 'preprint', 'not_finished']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['not_finished'].initial = True

    def clean_publication_year(self):
        year = self.cleaned_data.get('publication_year')
        return None if year == 0 else year

    def clean_publication_month(self):
        month = self.cleaned_data.get('publication_month')
        return None if month == 0 else month

    def clean_publication_day(self):
        day = self.cleaned_data.get('publication_day')
        return None if day == 0 else day
    
    def clean(self):
        cleaned_data = super().clean()

        year = cleaned_data.get('publication_year')
        month = cleaned_data.get('publication_month')
        day = cleaned_data.get('publication_day')

        if month and not year:
            self.add_error('publication_month', 'A year must be entered to specify a month.')

        if day and not month:
            self.add_error('publication_day', 'A month must be entered to specify a day.')

        if year and month and day:
            try:
                datetime.date(year, month, day)
            except ValueError:
                self.add_error('publication_day', f'The day ({day}) is not valid for the selected month and year.')
        
        return cleaned_data

class StudyCohortForm(forms.ModelForm):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        last_20_cohort_pks = StudyCohort.objects.order_by('-created_at').values_list('pk', flat=True)[:20]

        disease_queryset = Disease.objects.annotate(
            recent_cohort_count=Count('study_cohorts', filter=Q(study_cohorts__pk__in=list(last_20_cohort_pks))),
            total_cohort_count=Count('study_cohorts')
        ).order_by('-recent_cohort_count', '-total_cohort_count', 'name')

        self.fields['disease_tags'].queryset = disease_queryset

    class Meta:
        model = StudyCohort
        fields = ['disease_tags', 'note']

    
class GeneFilterForm(forms.Form):
    phenotype = forms.ModelChoiceField(   
        queryset = Disease.objects.annotate(gene_findings_count=Count('study_cohorts__gene_findings')).filter(gene_findings_count__gte=1).order_by('name'),
        required=False,
        empty_label="All Phenotypes",
        widget=forms.Select(attrs={'class': 'form-select'})
    )
    include_unstudied = forms.BooleanField(
        required=False,
        label="Include genes with no studies",
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
    )

class SetNewestStudyVersionForm(forms.Form):
    newest_version = forms.ModelChoiceField(
        queryset=Study.objects.none(),
        label="Newest version",
        widget=forms.Select(attrs={'class': 'form-select form-select-sm'}),
    )

    def __init__(self, *args, study=None, **kwargs):
        super().__init__(*args, **kwargs)
        if study:
            self.fields['newest_version'].queryset = Study.objects.exclude(pk=study.pk).exclude(
                newest_version__isnull=False,
                ).order_by('title')

class NetworkFilterForm(forms.Form):
    """The filters on the gene network page. Missing values take their defaults."""
    CONFIDENCE_CHOICES = [
        (400, 'Medium (0.4)'),
        (700, 'High (0.7)'),
        (900, 'Highest (0.9)'),
    ]
    DEFAULTS = {'min_studies': 2, 'min_score': 700}

    phenotype = GeneFilterForm.base_fields['phenotype']
    min_studies = forms.IntegerField(
        min_value=1,
        max_value=50,
        label='Found in at least',
        widget=forms.NumberInput(attrs={'class': 'form-control'}),
    )
    min_score = forms.TypedChoiceField(
        choices=CONFIDENCE_CHOICES,
        coerce=int,
        label='Interaction confidence',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    def __init__(self, data=None, *args, **kwargs):
        if data is not None:
            data = data.copy()
            for name, value in self.DEFAULTS.items():
                if not data.get(name):
                    data[name] = value
        super().__init__(data, *args, **kwargs)

from django.db import models
from solo.models import SingletonModel


class StringInteraction(models.Model):
    """
    A STRING protein-protein interaction between two genes with findings.

    Only interactions among genes that have findings are stored (a few tens of
    thousands of rows, not STRING's millions). Each pair is stored once, with
    the lower gene ID first. Filled by `import_molecule_data string`.
    """
    gene_a = models.ForeignKey('HgncGene', on_delete=models.CASCADE, related_name='+')
    gene_b = models.ForeignKey('HgncGene', on_delete=models.CASCADE, related_name='+')
    # STRING's combined score, 0 to 1000 (400 is medium confidence, 700 high, 900 highest)
    score = models.PositiveSmallIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['gene_a', 'gene_b'], name='unique_string_gene_pair'),
            models.CheckConstraint(condition=models.Q(gene_a__lt=models.F('gene_b')), name='string_gene_a_before_gene_b'),
        ]
        indexes = [models.Index(fields=['score'], name='stringinteraction_score_idx')]

    def __str__(self):
        return f'{self.gene_a} - {self.gene_b}: {self.score}'


class StringImport(SingletonModel):
    """When the interactions were last imported, and from which STRING version."""
    string_version = models.CharField(max_length=20, blank=True, default='')
    imported_at = models.DateTimeField(null=True, blank=True)
    # Genes with findings that STRING has no protein for, so they can't be in the network
    unmapped_symbols = models.JSONField(default=list, blank=True)

    def __str__(self):
        return 'STRING import'

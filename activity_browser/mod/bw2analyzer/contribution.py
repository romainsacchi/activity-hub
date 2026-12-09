from bw2analyzer import ContributionAnalysis

from activity_browser.bwutils.contribution_values import sort_contribution_values


class ABContributionAnalysis(ContributionAnalysis):
    """Brightway contribution analysis with Activity Browser cutoff options."""

    def sort_array(self, data, limit=25, limit_type="number", total=None):
        return sort_contribution_values(data, limit, limit_type, total)

# Distinguish inventory geography from method-weighted country contributions in edges

An aggregate inventory location can receive a factor calculated from a weighted set of countries. The primary edges map attributes each exchange to its recorded supplier or consumer location. A separate country view uses method-reported fallback components when available, because those weights describe characterization and the inventory retains its original geographic meaning.

Country components reconcile to their original aggregate contribution. Both views keep exchanges with unknown geometry in the assessment totals and audit. Unmatched exchanges have no applied factor or scored impact, while a characterized exchange can have a zero factor.

# Record computed Pathways scenario combinations

Pathways initializes its result array with zeros and can omit zero rows from its Parquet export. An assessment records which **Pathways scenario combinations** were computed, so saved charts show an actual zero and leave a gap for an unavailable or uncomputed year. The assessment retains this information with its original calculation inputs so reopening it yields the same interpretation.

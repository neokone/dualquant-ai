__version__ = "0.1.0"

# Bump whenever results can change for equal inputs (simulated prices or fills, costs, sizing).
# It enters every run id, so the trial registry never returns a result computed under older
# semantics.
# 1: opening quote stamped at the bar start, so it entered the previous bar and the decision at
#    that close saw it; market orders filled at the first intrabar extreme.
# 2: opening quote after the order latency, closing mark at the bar close, market orders fill at
#    the next bar open; entry size capped to the protected notional and leverage limits.
RESULTS_VERSION = 2

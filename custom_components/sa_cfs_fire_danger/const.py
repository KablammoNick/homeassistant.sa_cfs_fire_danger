from datetime import time, timedelta

DOMAIN = "sa_cfs_fire_danger"
CONF_DISTRICTS = "districts"
XML_URL = "https://data.eso.sa.gov.au/prod/cfs/criimson/fireDangerRating.xml"

# Fire danger "days" follow South Australian local time, regardless of HA's timezone.
SA_TIMEZONE = "Australia/Adelaide"

MAX_FORECAST_DAYS = 5

# The CFS publishes the next day's ratings between 16:30 and 17:30 SA time. Check
# often in that window (plus a margin for late updates), and hourly otherwise.
UPDATE_WINDOW_START = time(16, 30)
UPDATE_WINDOW_END = time(17, 45)
SCAN_INTERVAL = timedelta(hours=1)
UPDATE_WINDOW_SCAN_INTERVAL = timedelta(minutes=5)

# AFDRS ratings, lowest to highest. The index is the numeric "level".
RATINGS = ["No Rating", "Moderate", "High", "Extreme", "Catastrophic"]

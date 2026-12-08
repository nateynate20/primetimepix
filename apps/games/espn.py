"""ESPN scoreboard access shared by the score and schedule cron jobs.

ESPN's edge returns 403 to Railway egress IPs on site.api.espn.com while
site.web.api.espn.com serves the identical scoreboard, so hosts are tried in
order. If every host 403s, the jobs fetch via the web app's token-protected
proxy view instead.
"""
import requests
from django.conf import settings
from django.urls import reverse
from django.utils.crypto import salted_hmac

SCOREBOARD_PATH = "/apis/site/v2/sports/football/nfl/scoreboard"
SCOREBOARD_URLS = (
    "https://site.web.api.espn.com" + SCOREBOARD_PATH,
    "https://site.api.espn.com" + SCOREBOARD_PATH,
)
SCOREBOARD_URL = SCOREBOARD_URLS[0]
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "application/json",
}
ALLOWED_PARAMS = ("dates", "seasontype", "week")
PROXY_TOKEN_HEADER = "X-Espn-Proxy-Token"


def proxy_token():
    return salted_hmac("espn-scoreboard-proxy", "v1").hexdigest()


def clean_params(params):
    """Only numeric scoreboard filters, so the proxy can't fetch anything else."""
    return {
        k: str(params[k]) for k in ALLOWED_PARAMS
        if k in params and str(params[k]).isdigit()
    }


def fetch_direct(params, timeout=15):
    for url in SCOREBOARD_URLS:
        response = requests.get(
            url, params=clean_params(params), headers=HEADERS, timeout=timeout,
        )
        if response.status_code != 403:
            break
    return response


def fetch_scoreboard(params, timeout=15):
    """GET the ESPN scoreboard; returns (response, via_proxy)."""
    response = fetch_direct(params, timeout=timeout)
    if response.status_code != 403:
        return response, False
    proxied = requests.get(
        settings.SITE_URL.rstrip("/") + reverse("espn_scoreboard_proxy"),
        params=clean_params(params),
        headers={PROXY_TOKEN_HEADER: proxy_token()},
        timeout=timeout + 15,
    )
    return proxied, True

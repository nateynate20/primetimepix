from pathlib import Path
import os
from django.contrib.messages import constants as messages
from dotenv import load_dotenv

# Load .env for dev (ignored in production if env vars are set)
load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.getenv('SECRET_KEY', 'django-insecure-dev-key-change-in-production')
DEBUG = os.getenv('DEBUG', 'False').lower() == 'true'
ALLOWED_HOSTS = os.getenv('ALLOWED_HOSTS', 'localhost').split(',')

INSTALLED_APPS = [
    'import_export',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'anymail',
    'primetimepix.apps.PrimetimepixConfig',
    'apps.games.apps.GamesConfig',
    'apps.users.apps.UsersConfig',
    'apps.leagues.apps.LeaguesConfig',
    'apps.picks.apps.PicksConfig',
    'unfold',
    'unfold.contrib.filters',
    'django.contrib.admin',
    'django.contrib.auth',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'primetimepix.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'primetimepix' / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'apps.picks.context_processors.user_leagues',
                'primetimepix.context_processors.site_context',
            ],
        },
    },
]

WSGI_APPLICATION = 'primetimepix.wsgi.application'

# Password validators
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'America/New_York'
USE_I18N = True
USE_TZ = True

# Static & media
STATIC_URL = '/static/'
# Project static lives in the 'primetimepix' app's static/ dir, which is
# auto-discovered by the AppDirectoriesFinder — so no extra dir is needed here.
# (The old BASE_DIR/'primetimepix'/'static' entry pointed at a nonexistent
# nested path and only produced a harmless staticfiles.W004 warning.)
STATICFILES_DIRS = []
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_STORAGE = 'whitenoise.storage.CompressedManifestStaticFilesStorage'

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Auth
LOGIN_URL = '/users/login_user/'
LOGIN_REDIRECT_URL = '/users/dashboard/'
LOGOUT_REDIRECT_URL = '/'

# Messages
MESSAGE_TAGS = {
    messages.DEBUG: 'secondary',
    messages.INFO: 'info',
    messages.SUCCESS: 'success',
    messages.WARNING: 'warning',
    messages.ERROR: 'danger',
}

# Email
EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
EMAIL_HOST = os.getenv('EMAIL_HOST', 'smtp.gmail.com')
EMAIL_PORT = int(os.getenv('EMAIL_PORT', 587))
EMAIL_USE_TLS = os.getenv('EMAIL_USE_TLS', 'True').lower() == 'true'
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD', '')
DEFAULT_FROM_EMAIL = os.getenv('DEFAULT_FROM_EMAIL', 'noreply@primetimepix.com')
SERVER_EMAIL = DEFAULT_FROM_EMAIL

# Site info
SITE_ID = 1
SITE_URL = os.getenv('SITE_URL', 'http://localhost:8000')
SITE_NAME = 'PrimeTimePix'

# Analytics — opt-in via env vars, renders nothing when unset (so local/dev and
# tests stay clean). Supports GA4 and/or Plausible; set either or both.
GA_MEASUREMENT_ID = os.getenv('GA_MEASUREMENT_ID', '')
PLAUSIBLE_DOMAIN = os.getenv('PLAUSIBLE_DOMAIN', '')

# Web push (VAPID) — opt-in via env. When unset, push is disabled everywhere:
# the opt-in UI hides itself and send_web_push() is a no-op, so dev/tests stay
# clean. Generate a keypair once with:  python manage.py vapid_keys
VAPID_PUBLIC_KEY = os.getenv('VAPID_PUBLIC_KEY', '')
VAPID_PRIVATE_KEY = os.getenv('VAPID_PRIVATE_KEY', '')
VAPID_ADMIN_EMAIL = os.getenv('VAPID_ADMIN_EMAIL', 'support@primetimepixsports.com')

# Django Unfold Admin Theme
UNFOLD = {
    "SITE_TITLE": "PrimeTimePix Admin",
    "SITE_HEADER": "PrimeTimePix",
    "SITE_SYMBOL": "sports_football",
    "SHOW_HISTORY": True,
    "SHOW_VIEW_ON_SITE": True,
    "THEME": "dark",
    "COLORS": {
        "primary": {
            "50": "240 253 244",
            "100": "220 252 231",
            "200": "187 247 208",
            "300": "134 239 172",
            "400": "74 222 128",
            "500": "34 197 94",
            "600": "22 163 74",
            "700": "21 128 61",
            "800": "22 101 52",
            "900": "20 83 45",
            "950": "5 46 22",
        },
    },
    "SIDEBAR": {
        "show_search": True,
        "show_all_applications": True,
        "navigation": [
            {
                "title": "Core",
                "separator": True,
                "items": [
                    {
                        "title": "Dashboard",
                        "icon": "dashboard",
                        "link": "/admin/",
                    },
                ],
            },
            {
                "title": "Games & Picks",
                "separator": True,
                "items": [
                    {
                        "title": "Games",
                        "icon": "sports_football",
                        "link": "/admin/games/game/",
                    },
                    {
                        "title": "Picks",
                        "icon": "how_to_vote",
                        "link": "/admin/picks/pick/",
                    },
                    {
                        "title": "CPU Picks",
                        "icon": "smart_toy",
                        "link": "/admin/picks/cpupick/",
                    },
                    {
                        "title": "User Stats",
                        "icon": "leaderboard",
                        "link": "/admin/picks/userstats/",
                    },
                ],
            },
            {
                "title": "Users & Leagues",
                "separator": True,
                "items": [
                    {
                        "title": "Users",
                        "icon": "people",
                        "link": "/admin/auth/user/",
                    },
                    {
                        "title": "Profiles",
                        "icon": "badge",
                        "link": "/admin/users/profile/",
                    },
                    {
                        "title": "Leagues",
                        "icon": "groups",
                        "link": "/admin/leagues/league/",
                    },
                    {
                        "title": "Memberships",
                        "icon": "card_membership",
                        "link": "/admin/leagues/leaguemembership/",
                    },
                ],
            },
            {
                "title": "Communications",
                "separator": True,
                "items": [
                    {
                        "title": "Notifications",
                        "icon": "notifications",
                        "link": "/admin/users/notification/",
                    },
                    {
                        "title": "Reminder Logs",
                        "icon": "schedule_send",
                        "link": "/admin/users/reminderlog/",
                    },
                ],
            },
        ],
    },
}

PASSWORD_RESET_TIMEOUT = 259200  # 3 days in seconds
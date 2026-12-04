"""Production-style settings used by the Docker image.

Nothing here deploys itself: ``compose.yaml`` wires the services together and
``docs/DOCKER.md`` documents how to run them locally. TLS is expected to be
terminated in front of the stack, so the secure-cookie and redirect flags stay
enabled by default and can be relaxed for a local HTTP demo.
"""

from .base import *  # noqa: F403,F401

DEBUG = False
ALLOWED_HOSTS = env.list(  # noqa: F405
    "DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1"]
)

# WhiteNoise only runs in the container; local development keeps Django's
# staticfiles handling and avoids requiring a collected STATIC_ROOT.
MIDDLEWARE = [*MIDDLEWARE]  # noqa: F405
MIDDLEWARE.insert(1, "whitenoise.middleware.WhiteNoiseMiddleware")

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SESSION_COOKIE_SECURE = env.bool("DJANGO_SESSION_COOKIE_SECURE", default=True)  # noqa: F405
CSRF_COOKIE_SECURE = env.bool("DJANGO_CSRF_COOKIE_SECURE", default=True)  # noqa: F405
SECURE_SSL_REDIRECT = env.bool("DJANGO_SECURE_SSL_REDIRECT", default=True)  # noqa: F405
CSRF_TRUSTED_ORIGINS = env.list("DJANGO_CSRF_TRUSTED_ORIGINS", default=[])  # noqa: F405

from django.urls import path, register_converter
from rest_framework.routers import SimpleRouter

from . import views
from .publishing import SLUG_PATH


class NoteSlugConverter:
    """A note's slug, which can have periods (`time.is`), unlike Django's `slug`."""

    regex = SLUG_PATH

    def to_python(self, value):
        return value

    def to_url(self, value):
        return value


register_converter(NoteSlugConverter, "note_slug")

router = SimpleRouter()
router.register("sites", views.SiteViewSet, basename="site")

# What anyone can read: on the app's hosts, and the only API a blog has.
public_patterns = [
    path(
        "public/notes/",
        views.PublicNoteListView.as_view(),
        name="public-notes",
    ),
    path(
        "public/notes/<slug:handle>/<note_slug:slug>/",
        views.PublicNoteView.as_view(),
        name="public-note",
    ),
    path(
        "public/notes/<slug:handle>/<note_slug:slug>/images/<uuid:image_id>/",
        views.PublicNoteImageView.as_view(),
        name="public-note-image",
    ),
    path(
        "public/notes/<slug:handle>/<note_slug:slug>/files/<uuid:image_id>/",
        views.PublicNoteFileView.as_view(),
        name="public-note-file",
    ),
    path(
        "public/notes/<slug:handle>/<note_slug:slug>/links/<uuid:link_id>/image/",
        views.PublicNoteLinkImageView.as_view(),
        name="public-note-link-image",
    ),
    path(
        "public/notes/<slug:handle>/<note_slug:slug>/card/",
        views.PublicNoteCardView.as_view(),
        name="public-note-card",
    ),
    path(
        "public/legacy/<note_slug:slug>/",
        views.LegacyPublicNoteView.as_view(),
        name="public-legacy-note",
    ),
    path(
        "public/authors/<slug:handle>/",
        views.PublicAuthorView.as_view(),
        name="public-author",
    ),
    path(
        "public/authors/<slug:handle>/avatar/",
        views.PublicAuthorAvatarView.as_view(),
        name="public-author-avatar",
    ),
    path("public/site/", views.PublicSiteView.as_view(), name="public-site"),
    path(
        "public/site/avatar/",
        views.PublicSiteAvatarView.as_view(),
        name="public-site-avatar",
    ),
    path(
        "public/site/social-image/",
        views.PublicSiteSocialImageView.as_view(),
        name="public-site-social-image",
    ),
    path(
        "public/site/icon/",
        views.PublicSiteIconView.as_view(),
        name="public-site-icon",
    ),
    path(
        "public/site/letter-icon/",
        views.PublicSiteLetterIconView.as_view(),
        name="public-site-letter-icon",
    ),
    path(
        "public/sites/check/", views.SiteCheckView.as_view(), name="public-site-check"
    ),
]

urlpatterns = [*public_patterns, *router.urls]

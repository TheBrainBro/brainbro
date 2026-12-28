"""
What anyone can read, signed in or not: published notes and their images.
Nothing else of a note's owner is reachable from here, and a note taken down
answers 404 at once, as if it never existed.

On a blog's domain (`current_site(request)`) only that blog's notes exist.
"""

from django.conf import settings
from django.core.files.base import ContentFile
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponse
from django.urls import reverse
from rest_framework import generics, mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.generics import get_object_or_404
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import Profile
from apps.accounts.quota import file_size, room_error
from apps.accounts.views import AvatarSerializer
from apps.core import public_address
from apps.items.collection_images import make_square_image
from apps.items.models import Collection, Item, NoteImage, NoteLink
from apps.items.note_files import attachment_response
from apps.items.serializers import note_image_entry, note_link_preview
from apps.items.titles import linkable_titles, note_title

from .handles import public_handle
from .models import Site
from .pages import (
    author_name,
    cover_image,
    default_title,
    excerpt,
    letter_icon,
    public_avatar_url,
    public_image_url,
    public_site_avatar_url,
    site_author,
    social_card,
)
from .site_icons import make_site_icon
from .sites import (
    current_site,
    is_app_host,
    is_embed_host,
    listed_notes,
    normalize_hostname,
    public_urls,
    site_categories,
    site_notes,
    site_url,
    verified_sites,
)
from .social_cards import render_card
from .social_images import make_social_image
from .tasks import verify_site

# Long enough to spare the server, short enough that a note taken down stops
# showing its images soon, even through a cache in front.
IMAGE_MAX_AGE = 300


def published_notes(request):
    """Every published note on the server, or those of the blog being read."""
    if current_site(request):
        return site_notes(current_site(request))
    return Item.objects.filter(kind=Item.Kind.NOTE, published_at__isnull=False)


def published_note(request, handle, slug, queryset=None):
    queryset = queryset if queryset is not None else published_notes(request)
    return get_object_or_404(queryset, owner__profile__handle=handle, public_slug=slug)


def versioned(path, file):
    # The file name changes with the file, so it doubles as a cache buster.
    return f"{path}?v={file.name.rsplit('/', 1)[-1]}"


def public_images(note, handle):
    """The note's stored images and files, by `src`, at their public addresses."""
    images = {}
    for image in note.note_images.all():
        url = public_image_url(note, image, handle) if image.image else None
        file_url = None
        if image.original:
            path = reverse(
                "public-note-file", args=[handle, note.public_slug, image.id]
            )
            file_url = versioned(path, image.original)
        images[image.src] = note_image_entry(image, url, file_url)
    return images


def public_links(note, handle):
    """The previews of its card and embed links, with their images made public."""
    links = {}
    for link in note.note_links.all():
        preview = note_link_preview(link)
        if link.image:
            path = reverse(
                "public-note-link-image", args=[handle, note.public_slug, link.id]
            )
            preview["image_url"] = versioned(path, link.image)
        links[link.url] = preview
    return links


def linked_notes(request, note):
    """
    The titles `[[Title]]` finds the owner's published notes by, as
    `[{"url", "title"}]`. Links are resolved against all of the owner's
    notes first (see `linkable_titles`): a title that finds a private note
    is left out, so the link reads as plain text and never leads anywhere else.
    On a blog, so is a note with no address there (see `public_urls`).
    """
    notes = list(
        Item.objects.filter(owner_id=note.owner_id, kind=Item.Kind.NOTE)
        .only("id", "owner_id", "title", "body", "public_slug", "published_at")
        .order_by("created_at")
    )
    by_id = {candidate.id: candidate for candidate in notes}
    seen = set()
    targets = []
    for note_id, title in linkable_titles(notes):
        key = title.lower()
        if key in seen:
            continue
        seen.add(key)
        target = by_id[note_id]
        if target.published_at:
            targets.append((target, title))
    urls = public_urls([target for target, _ in targets], current_site(request))
    return [
        {"url": urls[target.id], "title": title}
        for target, title in targets
        if urls[target.id]
    ]


def note_list(notes):
    """Those of `notes` that lists show, with what a card needs, newest first."""
    return (
        listed_notes(notes)
        .only(
            "id",
            "owner_id",
            "title",
            "body",
            "public_slug",
            "published_at",
            "public_description",
            "public_image",
        )
        .prefetch_related("note_images")
        .order_by("-published_at")
    )


def note_summaries(notes, site):
    """Each note as a list shows it: its title, the start of its text, its cover."""
    urls = public_urls(notes, site)
    handles = dict(
        Profile.objects.filter(
            user_id__in={note.owner_id for note in notes}
        ).values_list("user_id", "handle")
    )
    summaries = []
    for note in notes:
        cover = cover_image(note, note.note_images.all())
        handle = handles.get(note.owner_id)
        summaries.append(
            {
                "slug": note.public_slug,
                "title": note.title or note_title(note.body),
                "published_at": note.published_at,
                "url": urls[note.id],
                "excerpt": note.public_description or excerpt(note.body),
                "image_url": public_image_url(note, cover, handle) if cover else None,
            }
        )
    return summaries


def listed_categories(site):
    """The blog's categories with something listed in them."""
    return [
        category
        for category in site_categories(site)
        if listed_notes(site_notes(site, category)).exists()
    ]


class PublicNoteListView(generics.ListAPIView):
    """
    `/p/`: every listed note on the server, the last published first; on
    a blog, its notes (`?category=<slug>`: those in one of its categories);
    with `?author=<handle>`, that author's. Each with its address.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def get_queryset(self):
        notes = published_notes(self.request)
        site = current_site(self.request)
        if site is not None and (slug := self.request.query_params.get("category")):
            category = next((c for c in site_categories(site) if c.slug == slug), None)
            if category is None:
                raise Http404
            notes = site_notes(site, category)
        if handle := self.request.query_params.get("author"):
            notes = notes.filter(owner__profile__handle=handle)
        return note_list(notes)

    def list(self, request, *args, **kwargs):
        notes = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response(note_summaries(notes, current_site(request)))


class PublicNoteView(APIView):
    """
    One published note: its Markdown, with its images, link previews, the
    published notes its `[[links]]` lead to and its author's display name.
    Never the owner's account, its collections or anything else about it.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, handle, slug):
        note = published_note(
            request,
            handle,
            slug,
            published_notes(request).prefetch_related("note_images", "note_links"),
        )
        site = current_site(request)
        return Response(
            {
                "slug": note.public_slug,
                "handle": handle,
                "title": note.title or note_title(note.body),
                "body": note.body,
                "published_at": note.published_at,
                "edited_at": note.edited_at,
                # The owner's display name, never their username; "" without
                # one. On a blog, whoever signs it.
                "author": site_author(site) if site else author_name(note),
                "avatar_url": (
                    public_site_avatar_url(site)
                    if site
                    else public_avatar_url(
                        Profile.objects.filter(user_id=note.owner_id).first()
                    )
                ),
                "images": public_images(note, handle),
                "links": public_links(note, handle),
                "notes": linked_notes(request, note),
            }
        )


class LegacyPublicNoteView(APIView):
    """
    Where `/p/<slug>`, the address notes had before handles, lives now:
    `{url}`, while one published note has that slug.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, slug):
        notes = list(
            published_notes(request)
            .filter(public_slug=slug)
            .only("id", "owner_id", "public_slug")[:2]
        )
        if len(notes) != 1:
            raise Http404
        return Response({"url": public_urls(notes)[notes[0].id]})


def image_response(file, content_type="image/webp"):
    if not file:
        raise Http404
    response = FileResponse(file.open("rb"), content_type=content_type)
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = f"public, max-age={IMAGE_MAX_AGE}"
    return response


class PublicNoteImageView(APIView):
    """An image of a published note: only its own, only while it is published."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, handle, slug, image_id):
        note = published_note(request, handle, slug)
        image = get_object_or_404(NoteImage, id=image_id, note=note)
        return image_response(image.image)


class PublicNoteFileView(APIView):
    """A file pasted into a published note, as for its images."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, handle, slug, image_id):
        note = published_note(request, handle, slug)
        attachment = get_object_or_404(NoteImage, id=image_id, note=note)
        response = attachment_response(request, attachment)
        response["Cache-Control"] = f"public, max-age={IMAGE_MAX_AGE}"
        return response


class PublicNoteLinkImageView(APIView):
    """The image of a card link in a published note."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, handle, slug, link_id):
        note = published_note(request, handle, slug)
        link = get_object_or_404(NoteLink, id=link_id, note=note)
        return image_response(link.image)


class PublicNoteCardView(APIView):
    """
    A published note's social card: the image its shared link shows when it
    has none of its own. 404 when its title has nothing the card can draw.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, handle, slug):
        note = published_note(request, handle, slug)
        title = note.public_title or default_title(note)
        card = social_card(request, note, title)
        image = card and render_card(card.title, card.label, card.picture, card.initial)
        if not image:
            raise Http404
        response = HttpResponse(image, content_type="image/jpeg")
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = f"public, max-age={IMAGE_MAX_AGE}"
        return response


class PublicAuthorView(APIView):
    """
    `/@<handle>`, an author's page: `{handle, author}`, their display name
    ("" without one). Never their username. Their notes are listed by
    `/api/public/notes/?author=<handle>`.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, handle):
        if current_site(request) is not None:
            raise Http404
        profile = get_object_or_404(Profile, handle=handle)
        return Response(
            {
                "handle": profile.handle,
                "author": profile.display_name,
                "avatar_url": public_avatar_url(profile),
            }
        )


class PublicAuthorAvatarView(APIView):
    """
    An author's photo, for their public pages. Only while they have a
    published note: someone who publishes nothing never shows theirs. On a
    blog, only its owner's.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, handle):
        profile = get_object_or_404(Profile, handle=handle)
        if not published_notes(request).filter(owner_id=profile.user_id).exists():
            raise Http404
        return image_response(profile.avatar)


class PublicSiteView(APIView):
    """
    The blog being read: its name, blurb, author, handle, links and
    categories. 404 off a blog.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        site = current_site(request)
        if site is None:
            raise Http404
        return Response(
            {
                "hostname": site.hostname,
                "title": site.name,
                "description": site.description,
                "author": site_author(site),
                "show_author": site.show_author,
                "handle": public_handle(site.owner_id),
                "avatar_url": public_site_avatar_url(site),
                "links": site.links,
                "powered_by": site.powered_by,
                # Those with something listed in them.
                "categories": [
                    {"slug": category.slug, "name": category.name}
                    for category in listed_categories(site)
                ],
            }
        )


class PublicSiteAvatarView(APIView):
    """The blog's own photo. 404 off a blog, or when it uses its owner's."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        site = current_site(request)
        if site is None:
            raise Http404
        return image_response(site.avatar)


class PublicSiteSocialImageView(APIView):
    """The blog's social image. 404 off a blog, or when it has none."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        site = current_site(request)
        if site is None:
            raise Http404
        return image_response(site.social_image, content_type="image/jpeg")


class PublicSiteIconView(APIView):
    """The blog's icon. 404 off a blog, or when it has none."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        site = current_site(request)
        if site is None:
            raise Http404
        return image_response(site.icon, content_type="image/png")


class PublicSiteLetterIconView(APIView):
    """
    The blog's first letter as an icon, for the tab of a blog with no icon,
    no avatar and "Powered by BrainBro" off. 404 off a blog.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        site = current_site(request)
        if site is None:
            raise Http404
        response = HttpResponse(letter_icon(site), content_type="image/svg+xml")
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = f"public, max-age={IMAGE_MAX_AGE}"
        return response


class SiteCheckView(APIView):
    """
    `?domain=<hostname>`: 200 if it is a verified blog's or the embed host,
    404 otherwise. A reverse proxy that issues certificates on demand
    (Caddy's `ask`) asks this before getting one, so it never gets one for a
    domain nobody added.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        hostname = normalize_hostname(request.query_params.get("domain", ""))
        if is_embed_host(hostname):
            return HttpResponse(status=200)
        if not hostname or not verified_sites().filter(hostname=hostname).exists():
            raise Http404
        return HttpResponse(status=200)


def web_address(value):
    # Nothing that runs: `javascript:` and the like never reach a page.
    if not value.lower().startswith(("https://", "http://")):
        raise serializers.ValidationError("Use a web address (https://...).")
    return value


class SiteLinkSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=60)
    url = serializers.URLField(max_length=500)

    def validate_url(self, value):
        return web_address(value)


MAX_SITE_LINKS = 10


class SiteSerializer(serializers.ModelSerializer):
    # Checked by hand: it is normalized first, and unique once verified only.
    hostname = serializers.CharField(max_length=253)
    collection = serializers.PrimaryKeyRelatedField(
        queryset=Collection.objects.none(), allow_null=True, required=False
    )
    url = serializers.SerializerMethodField()
    records = serializers.SerializerMethodField()
    avatar_url = serializers.SerializerMethodField()
    social_image_url = serializers.SerializerMethodField()
    icon_url = serializers.SerializerMethodField()
    links = serializers.ListField(
        child=SiteLinkSerializer(), max_length=MAX_SITE_LINKS, required=False
    )

    class Meta:
        model = Site
        fields = [
            "id",
            "hostname",
            "collection",
            "title",
            "description",
            "author",
            "author_url",
            "show_author",
            "avatar_url",
            "social_image_url",
            "icon_url",
            "links",
            "powered_by",
            "status",
            "checked_at",
            "verified_at",
            "pending_hostname",
            "pending_status",
            "url",
            "records",
            "created_at",
        ]
        read_only_fields = [
            "status",
            "checked_at",
            "verified_at",
            "pending_hostname",
            "pending_status",
            "created_at",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        if request is not None:
            self.fields["collection"].queryset = Collection.objects.filter(
                owner=request.user
            )

    def validate_hostname(self, value):
        hostname = normalize_hostname(value)
        if not hostname:
            raise serializers.ValidationError("Enter a domain, like blog.example.com.")
        if is_app_host(hostname):
            raise serializers.ValidationError("This is BrainBro's own address.")
        user = self.context["request"].user
        others = Site.objects.all()
        if self.instance is not None:
            others = others.exclude(pk=self.instance.pk)
        if (
            others.filter(owner=user)
            .filter(Q(hostname=hostname) | Q(pending_hostname=hostname))
            .exists()
        ):
            raise serializers.ValidationError("You already have a blog on this domain.")
        if others.filter(hostname=hostname, status=Site.Status.VERIFIED).exists():
            raise serializers.ValidationError("Another blog already uses this domain.")
        return hostname

    def validate_author_url(self, value):
        return web_address(value) if value else value

    def validate_links(self, value):
        return [{"name": link["name"], "url": link["url"]} for link in value]

    def get_url(self, site):
        return site_url(site)

    def get_avatar_url(self, site):
        """Its own photo, for its owner; None when it uses the profile's."""
        if not site.avatar:
            return None
        return versioned(reverse("site-avatar", args=[site.id]), site.avatar)

    def get_social_image_url(self, site):
        """Its social image, for its owner; None without one."""
        if not site.social_image:
            return None
        return versioned(
            reverse("site-social-image", args=[site.id]), site.social_image
        )

    def get_icon_url(self, site):
        """Its icon, for its owner; None without one."""
        if not site.icon:
            return None
        return versioned(reverse("site-icon", args=[site.id]), site.icon)

    def get_records(self, site):
        """
        The DNS records its owner adds, for the domain it is moving to if it
        is: where it points, and the proof.
        """
        request = self.context["request"]
        hostname = site.domain_to_verify
        target = (
            settings.SITE_CNAME_TARGET
            or public_address.host()
            or request.get_host().split(":")[0]
        )
        records = [{"type": "CNAME", "name": hostname, "value": target}]
        # Root domains can't have a CNAME at many DNS providers.
        if settings.SITE_IPV4:
            records.append({"type": "A", "name": hostname, "value": settings.SITE_IPV4})
        records.append(
            {
                "type": "TXT",
                "name": site.verification_name,
                "value": site.verification_value,
            }
        )
        return records

    def update(self, instance, validated_data):
        if "hostname" not in validated_data:
            return super().update(instance, validated_data)
        hostname = validated_data["hostname"]
        # Sending its current domain calls a move off.
        instance.pending_hostname = ""
        instance.pending_status = Site.Status.UNVERIFIED
        if hostname != instance.hostname:
            if instance.is_verified:
                # It keeps serving where it is until the new domain is verified.
                instance.pending_hostname = validated_data.pop("hostname")
            else:
                # It serves nothing yet, so there is nothing to keep up.
                instance.status = Site.Status.UNVERIFIED
                instance.checked_at = None
                instance.verified_at = None
        return super().update(instance, validated_data)


class SiteViewSet(
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """The user's blogs on their own domains."""

    serializer_class = SiteSerializer
    pagination_class = None

    def get_queryset(self):
        return Site.objects.filter(owner=self.request.user).select_related("collection")

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)

    @action(detail=True, methods=["post"])
    def verify(self, request, pk=None):
        """Looks the TXT record up (in the worker); the site says how it went."""
        site = self.get_object()
        site.start_check()
        verify_site.delay(str(site.id))
        site.refresh_from_db()
        return Response(self.get_serializer(site).data, status=status.HTTP_202_ACCEPTED)

    def own_image(self, request, field, content_type, make):
        """GET one of the blog's images, POST a new one (`file`), DELETE it."""
        site = self.get_object()
        image = getattr(site, field)
        if request.method == "GET":
            if not image:
                raise Http404
            response = FileResponse(image.open("rb"), content_type=content_type)
            # The URL carries a per-file version, so the content never changes.
            response["Cache-Control"] = "private, max-age=31536000, immutable"
            return response

        old = image.name if image else None
        storage = image.storage
        if request.method == "POST":
            upload = AvatarSerializer(data=request.data)
            upload.is_valid(raise_exception=True)
            data = make(upload.validated_data["file"])
            if data is None:
                raise serializers.ValidationError(
                    {"file": "Use a JPEG, PNG, GIF or WebP image under 2 MB."}
                )
            error = room_error(request.user, len(data), freed=file_size(image))
            if error:
                raise serializers.ValidationError({"file": error})
            # The name comes from the field's `upload_to`.
            image.save(field, ContentFile(data), save=False)
        else:
            setattr(site, field, "")
        site.save(update_fields=[field, "updated_at"])
        if old:
            storage.delete(old)
        return Response(self.get_serializer(site).data)

    @action(detail=True, methods=["get", "post", "delete"])
    def avatar(self, request, pk=None):
        """The blog's own photo."""
        return self.own_image(request, "avatar", "image/webp", make_square_image)

    @action(detail=True, methods=["get", "post", "delete"], url_path="social-image")
    def social_image(self, request, pk=None):
        """What links to its pages with no image of their own show."""
        return self.own_image(request, "social_image", "image/jpeg", make_social_image)

    @action(detail=True, methods=["get", "post", "delete"])
    def icon(self, request, pk=None):
        """What the browser tab shows for it."""
        return self.own_image(request, "icon", "image/png", make_site_icon)

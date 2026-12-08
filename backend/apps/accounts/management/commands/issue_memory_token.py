from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import ApiToken, Permission
from apps.items.models import Collection


class Command(BaseCommand):
    help = "Issue a revocable MCP-only credential for one owned memory collection."

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("collection_id")
        parser.add_argument("--name", default="Hermes memory")
        parser.add_argument("--write", action="store_true")

    @transaction.atomic
    def handle(self, *args, **options):
        user = (
            get_user_model()
            .objects.filter(username=options["username"], is_active=True)
            .first()
        )
        if user is None:
            raise CommandError("No matching owned collection.")
        try:
            collection = Collection.objects.filter(
                owner=user, id=options["collection_id"], is_sample=False
            ).first()
        except (ValueError, TypeError, ValidationError):
            collection = None
        if collection is None:
            raise CommandError("No matching owned collection.")
        permissions = [Permission.READ]
        if options["write"]:
            permissions += [Permission.CAPTURE, Permission.EDIT]
        name = options["name"]
        if not name.strip() or len(name) > 100:
            raise CommandError("Name must contain 1–100 characters.")
        key = ApiToken.new_key()
        token = ApiToken(
            owner=user,
            name=name,
            memory_collection_id=collection.id,
            permissions=permissions,
        )
        token.set_key(key)
        token.save()
        self.stdout.write(key)

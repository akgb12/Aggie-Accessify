from django.core.management.base import BaseCommand, CommandError

from accounts.models import User


class Command(BaseCommand):
    help = "Make an account an admin or a user. The first admin is made this way."

    def add_arguments(self, parser) -> None:
        parser.add_argument("username")
        parser.add_argument("role", choices=[role.value for role in User.Role])

    def handle(self, *args, **options) -> None:
        username = options["username"].strip().lower()
        updated = User.objects.filter(username=username).update(role=options["role"])
        if not updated:
            raise CommandError(f"No account named {username}.")
        self.stdout.write(
            f"{username} is now {'an admin' if options['role'] == 'admin' else 'a user'}."
        )

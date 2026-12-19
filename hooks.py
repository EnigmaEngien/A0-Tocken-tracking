from usr.plugins.token_tracking.helpers import store


def install():
    """Create or migrate the metadata-only usage database. Safe to rerun."""
    store.initialize()


def pre_update():
    """The plugin owns no background process; SQLite migrations are transactional."""


def uninstall():
    """Preserve usage history for reinstalls; remove only code and registrations."""

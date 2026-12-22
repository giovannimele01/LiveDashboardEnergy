from app.services.refresh import RefreshService, get_refresh_service


def get_current_user() -> None:
    """Extension point for authentication (JWT / roles in a corporate setting). No-op for now."""
    return None


def refresh_service() -> RefreshService:
    return get_refresh_service()

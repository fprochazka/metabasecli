"""Base client with session management and request helpers.

This module provides the core HTTP client functionality for the Metabase API,
including authentication, session management, and automatic session refresh.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, cast

import httpx

__all__ = [
    "MetabaseAPIError",
    "AuthenticationError",
    "NotFoundError",
    "SessionExpiredError",
    "PermissionDeniedError",
    "BaseClient",
    "MetabaseClient",
]

if TYPE_CHECKING:
    from .auth import AuthClient
    from .cards import CardsClient
    from .collections import CollectionsClient
    from .dashboards import DashboardsClient
    from .databases import DatabasesClient
    from .search import SearchClient

from ..constants import HTTP_TIMEOUT_SECONDS
from ..models.auth import AuthConfig, AuthMethod

logger = logging.getLogger(__name__)


class MetabaseAPIError(Exception):
    """Raised when the Metabase API returns an error."""

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        response: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.response = response


class AuthenticationError(MetabaseAPIError):
    """Raised when authentication fails."""


class NotFoundError(MetabaseAPIError):
    """Raised when a resource is not found."""


class SessionExpiredError(AuthenticationError):
    """Raised when the session has expired."""


class PermissionDeniedError(MetabaseAPIError):
    """Raised when the user lacks permission to access a resource."""


class BaseClient:
    """Base HTTP client with session management."""

    def __init__(self, config: AuthConfig):
        self.config = config
        self._client: httpx.Client | None = None
        self._refreshing_session: bool = False
        self.request_count: int = 0

    @property
    def base_url(self) -> str:
        """Get the base URL for API requests."""
        return f"{self.config.url.rstrip('/')}/api"

    def _get_auth_headers(self) -> dict[str, str]:
        """Get authentication headers based on auth method."""
        if self.config.auth_method == AuthMethod.API_KEY:
            if not self.config.api_key:
                raise AuthenticationError("API key not configured")
            return {"x-api-key": self.config.api_key}

        if self.config.auth_method in (AuthMethod.SESSION_ID, AuthMethod.CREDENTIALS):
            if not self.config.session_id:
                raise AuthenticationError("Session ID not available")
            return {"x-metabase-session": self.config.session_id}

        raise AuthenticationError(f"Unknown auth method: {self.config.auth_method}")

    def _get_client(self) -> httpx.Client:
        """Get or create the HTTP client."""
        if self._client is None:
            self._client = httpx.Client(
                base_url=self.base_url,
                headers={
                    "Content-Type": "application/json",
                    **self._get_auth_headers(),
                },
                timeout=HTTP_TIMEOUT_SECONDS,
            )
        return self._client

    def _reset_client(self) -> None:
        """Reset the HTTP client to pick up new auth headers."""
        if self._client is not None:
            self._client.close()
            self._client = None

    def _refresh_session(self) -> bool:
        """Attempt to refresh the session using stored credentials.

        Returns:
            True if refresh was successful, False otherwise.
        """
        if self._refreshing_session:
            return False

        if self.config.auth_method != AuthMethod.CREDENTIALS:
            return False

        if not self.config.username or not self.config.password:
            return False

        self._refreshing_session = True
        try:
            logger.debug("Attempting to refresh session with stored credentials")

            # Login with credentials to get a new session
            response = httpx.post(
                f"{self.base_url}/session",
                json={
                    "username": self.config.username,
                    "password": self.config.password,
                },
                headers={"Content-Type": "application/json"},
                timeout=HTTP_TIMEOUT_SECONDS,
            )

            if response.status_code != 200:
                logger.warning("Failed to refresh session: %s", response.status_code)
                return False

            data = response.json()
            new_session_id = data.get("id")
            if not new_session_id:
                logger.warning("No session ID in refresh response")
                return False

            # Update config and persist
            self.config.session_id = new_session_id
            self._reset_client()

            # Save the new session to config file
            from ..config import update_session_id

            update_session_id(new_session_id, self.config.profile)

            logger.debug("Session refreshed successfully")
            return True
        except Exception as e:
            logger.warning("Failed to refresh session: %s", e)
            return False
        finally:
            self._refreshing_session = False

    def _safe_json(self, response: httpx.Response) -> dict[str, Any] | None:
        """Safely parse JSON from response, returning None if not JSON."""
        if not response.content:
            return None
        try:
            return cast("dict[str, Any] | None", response.json())
        except (ValueError, UnicodeDecodeError):
            return None

    def _handle_response(self, response: httpx.Response) -> Any:
        """Handle API response, raising appropriate errors."""
        if response.status_code == 401:
            response_data = self._safe_json(response)
            # Session-based auth (SESSION_ID or CREDENTIALS) means the session expired;
            # API_KEY auth means the key itself is invalid.
            if self.config.auth_method in (
                AuthMethod.SESSION_ID,
                AuthMethod.CREDENTIALS,
            ):
                raise SessionExpiredError(
                    "Session expired",
                    status_code=401,
                    response=response_data,
                )
            else:
                raise AuthenticationError(
                    "Authentication failed",
                    status_code=401,
                    response=response_data,
                )

        if response.status_code == 403:
            raise PermissionDeniedError(
                "Permission denied",
                status_code=403,
                response=self._safe_json(response),
            )

        if response.status_code == 404:
            raise NotFoundError(
                "Resource not found",
                status_code=404,
                response=self._safe_json(response),
            )

        if response.status_code >= 400:
            error_data = self._safe_json(response) or {}
            message = error_data.get("message", f"API error: {response.status_code}")
            raise MetabaseAPIError(
                message,
                status_code=response.status_code,
                response=error_data,
            )

        if not response.content:
            return None

        return response.json()

    def _dispatch(
        self,
        client: httpx.Client,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        json: Any | None = None,
    ) -> httpx.Response:
        """Dispatch an HTTP request for any method, sending both params and body.

        httpx omits the request body when ``json`` is ``None``, so passing both
        arguments for every verb is behavior-preserving for the typed callers
        (GET carried only params, POST/PUT only a body) while also supporting
        arbitrary method/params/body combinations for the ``api`` passthrough.

        Args:
            client: The HTTP client to use.
            method: HTTP method (GET, POST, PUT, PATCH, DELETE).
            path: API path (may include a query string).
            params: Query parameters.
            json: JSON body.

        Returns:
            The raw HTTP response.
        """
        self.request_count += 1
        return client.request(method, path, params=params, json=json)

    def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> Any:
        """Make an HTTP request with automatic session refresh on 401.

        Args:
            method: HTTP method (GET, POST, PUT, DELETE).
            path: API path.
            params: Query parameters (for GET requests).
            json: JSON body (for POST/PUT requests).

        Returns:
            Parsed JSON response.
        """
        response = self._dispatch(self._get_client(), method, path, params, json)

        # Check for auth failure and try to refresh
        if response.status_code == 401 and self._refresh_session():
            # Retry the request with the new session
            response = self._dispatch(self._get_client(), method, path, params, json)

        return self._handle_response(response)

    def request_raw(
        self,
        method: str,
        path: str,
        json_body: Any | None = None,
    ) -> httpx.Response:
        """Make a raw request and return the unmapped ``httpx.Response``.

        Keeps the 401 auto-refresh loop but skips the typed-exception mapping in
        ``_handle_response``, so callers can render the server's actual status
        and body verbatim (used by the ``api`` passthrough command). The path
        may carry an inline query string.

        Args:
            method: HTTP method (GET, POST, PUT, PATCH, DELETE).
            path: API path, optionally including a query string.
            json_body: Parsed JSON request body, or None to send no body.

        Returns:
            The raw HTTP response, regardless of status code.
        """
        response = self._dispatch(self._get_client(), method, path, json=json_body)

        if response.status_code == 401 and self._refresh_session():
            response = self._dispatch(self._get_client(), method, path, json=json_body)

        return response

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """Make a GET request."""
        return self._request("GET", path, params=params)

    def post(self, path: str, json: dict[str, Any] | None = None) -> Any:
        """Make a POST request."""
        return self._request("POST", path, json=json)

    def put(self, path: str, json: dict[str, Any] | None = None) -> Any:
        """Make a PUT request."""
        return self._request("PUT", path, json=json)

    def delete(self, path: str) -> Any:
        """Make a DELETE request."""
        return self._request("DELETE", path)

    def close(self) -> None:
        """Close the HTTP client."""
        if self._client is not None:
            self._client.close()
            self._client = None


class MetabaseClient(BaseClient):
    """Main Metabase API client combining all resource clients.

    This is the primary entry point for API interactions.
    Individual resource clients (auth, databases, etc.) are lazily initialized.
    """

    def __init__(self, config: AuthConfig):
        super().__init__(config)
        self._auth: AuthClient | None = None
        self._databases: DatabasesClient | None = None
        self._collections: CollectionsClient | None = None
        self._cards: CardsClient | None = None
        self._dashboards: DashboardsClient | None = None
        self._search: SearchClient | None = None

    @property
    def auth(self) -> AuthClient:
        """Get the auth client."""
        if self._auth is None:
            from .auth import AuthClient

            self._auth = AuthClient(self)
        return self._auth

    @property
    def databases(self) -> DatabasesClient:
        """Get the databases client."""
        if self._databases is None:
            from .databases import DatabasesClient

            self._databases = DatabasesClient(self)
        return self._databases

    @property
    def collections(self) -> CollectionsClient:
        """Get the collections client."""
        if self._collections is None:
            from .collections import CollectionsClient

            self._collections = CollectionsClient(self)
        return self._collections

    @property
    def cards(self) -> CardsClient:
        """Get the cards client."""
        if self._cards is None:
            from .cards import CardsClient

            self._cards = CardsClient(self)
        return self._cards

    @property
    def dashboards(self) -> DashboardsClient:
        """Get the dashboards client."""
        if self._dashboards is None:
            from .dashboards import DashboardsClient

            self._dashboards = DashboardsClient(self)
        return self._dashboards

    @property
    def search(self) -> SearchClient:
        """Get the search client."""
        if self._search is None:
            from .search import SearchClient

            self._search = SearchClient(self)
        return self._search

import logging
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote
import requests
from django.utils import timezone
from .token_manager import TokenManager, TokenError, TokenRevokedError

logger = logging.getLogger(__name__)

GMAIL_API_BASE_URL = "https://gmail.googleapis.com/gmail/v1/users/me"


class GmailApiError(Exception):
    """Base exception for Gmail API interactions."""
    pass


class GmailRateLimitError(GmailApiError):
    """Raised on 429 rate limit or quota exceeded."""
    pass


class GmailHistoryExpiredError(GmailApiError):
    """Raised when startHistoryId is too old (404 / HISTORY_ID_NOT_FOUND)."""
    pass


class GmailClient:
    """Client for Google Gmail REST API using OAuth 2.0 access tokens."""

    def __init__(self, email_account):
        self.email_account = email_account

    def _get_headers(self) -> Dict[str, str]:
        token = TokenManager.get_valid_access_token(self.email_account)
        return {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }

    def _request(
        self,
        method: str,
        endpoint: str,
        params: Optional[Dict[str, Any]] = None,
        json_data: Optional[Dict[str, Any]] = None,
        retries: int = 2,
    ) -> requests.Response:
        url = f"{GMAIL_API_BASE_URL}/{endpoint.lstrip('/')}"
        last_exc = None

        for attempt in range(retries + 1):
            headers = self._get_headers()
            try:
                resp = requests.request(
                    method=method,
                    url=url,
                    headers=headers,
                    params=params,
                    json=json_data,
                    timeout=20,
                )
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < retries:
                    time.sleep(1.0 * (2 ** attempt))
                    continue
                raise GmailApiError(f"Network error calling Gmail API: {exc}") from exc

            if resp.status_code == 200:
                return resp

            if resp.status_code == 429 or (resp.status_code == 403 and "rateLimitExceeded" in resp.text):
                if attempt < retries:
                    time.sleep(2.0 * (2 ** attempt))
                    continue
                raise GmailRateLimitError("Gmail API rate limit exceeded.")

            if resp.status_code == 404 and "history" in endpoint:
                raise GmailHistoryExpiredError(f"Gmail history cursor expired: {resp.text}")

            if resp.status_code == 401:
                # Token may have expired just now; clear cached token and retry once
                setattr(self.email_account, "_transient_access_token", None)
                if attempt < retries:
                    continue
                raise TokenRevokedError("Gmail API returned 401 Unauthorized.")

            if resp.status_code >= 500 and attempt < retries:
                time.sleep(1.0 * (2 ** attempt))
                continue

            # Unhandled error
            raise GmailApiError(f"Gmail API error {resp.status_code}: {resp.text[:300]}")

        raise GmailApiError(f"Gmail API request failed after {retries} retries: {last_exc}")

    def list_messages(
        self,
        query: str = "",
        max_results: int = 50,
        page_token: Optional[str] = None,
    ) -> Tuple[List[Dict[str, str]], Optional[str], Optional[int]]:
        """List messages matching query.

        Returns (messages_list, next_page_token, result_size_estimate).
        Each item has 'id' and 'threadId'.
        """
        params: Dict[str, Any] = {
            "maxResults": min(max(max_results, 1), 100),
        }
        if query:
            params["q"] = query
        if page_token:
            params["pageToken"] = page_token

        resp = self._request("GET", "messages", params=params)
        data = resp.json()
        messages = data.get("messages", [])
        next_page = data.get("nextPageToken")
        estimate = data.get("resultSizeEstimate")
        return messages, next_page, estimate

    def get_message(self, message_id: str, format_type: str = "full") -> Dict[str, Any]:
        """Fetch full details of a specific message by ID."""
        params = {"format": format_type}
        safe_id = quote(str(message_id), safe="")
        resp = self._request("GET", f"messages/{safe_id}", params=params)
        return resp.json()

    def list_history(
        self,
        start_history_id: str,
        max_results: int = 50,
        page_token: Optional[str] = None,
    ) -> Tuple[List[Dict[str, Any]], Optional[str], Optional[str]]:
        """List mailbox history records starting at start_history_id.

        Returns (history_records, next_page_token, latest_history_id).
        """
        params: Dict[str, Any] = {
            "startHistoryId": start_history_id,
            "maxResults": min(max(max_results, 1), 100),
            "historyTypes": "messageAdded",
        }
        if page_token:
            params["pageToken"] = page_token

        resp = self._request("GET", "history", params=params)
        data = resp.json()
        history = data.get("history", [])
        next_page = data.get("nextPageToken")
        latest_history_id = data.get("historyId")
        return history, next_page, latest_history_id

    def get_profile(self) -> Dict[str, Any]:
        """Fetch basic Gmail profile of user (emailAddress, historyId)."""
        resp = self._request("GET", "profile")
        return resp.json()

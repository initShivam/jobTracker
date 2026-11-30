import base64
import email.utils
import html
import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

# Regular expressions for removing quoted reply headers
QUOTED_REPLY_PATTERNS = [
    re.compile(r"^\s*On\s+.+?wrote:\s*$", re.MULTILINE | re.IGNORECASE),
    re.compile(r"^\s*-+\s*Original Message\s*-+\s*$", re.MULTILINE | re.IGNORECASE),
    re.compile(r"^\s*From:\s+.+?Sent:\s+.+?To:\s+.+?Subject:\s+", re.MULTILINE | re.DOTALL | re.IGNORECASE),
    re.compile(r"^\s*_{10,}\s*$", re.MULTILINE),
]


class NormalizedEmail:
    """Clean representation of an ingested email."""

    def __init__(
        self,
        message_id: str,
        thread_id: str,
        subject: str,
        sender: str,
        sender_email: str,
        sender_name: str,
        received_at: Optional[datetime],
        snippet: str,
        clean_text: str,
        html_content: str = "",
        raw_headers: Optional[Dict[str, str]] = None,
    ):
        self.message_id = message_id
        self.thread_id = thread_id
        self.subject = subject
        self.sender = sender
        self.sender_email = sender_email
        self.sender_name = sender_name
        self.received_at = received_at
        self.snippet = snippet
        self.clean_text = clean_text
        self.html_content = html_content
        self.raw_headers = raw_headers or {}

    def __repr__(self):
        return f"<NormalizedEmail id={self.message_id} subject={self.subject[:30]!r}>"


class EmailNormalizer:
    """Extracts and cleans text content and metadata from Gmail API message objects."""

    @classmethod
    def parse_gmail_message(cls, raw_msg: Dict[str, Any]) -> NormalizedEmail:
        """Convert a raw Gmail API message dict into a NormalizedEmail."""
        message_id = raw_msg.get("id", "")
        thread_id = raw_msg.get("threadId", "")
        snippet = html.unescape(raw_msg.get("snippet", ""))

        payload = raw_msg.get("payload") or {}
        headers_list = payload.get("headers") or []
        headers_map: Dict[str, str] = {}
        for h in headers_list:
            headers_map[h.get("name", "").lower()] = h.get("value", "")

        subject = headers_map.get("subject", "").strip()
        sender_raw = headers_map.get("from", "").strip()
        sender_name, sender_email = email.utils.parseaddr(sender_raw)
        sender_email = sender_email.strip().lower()

        # Parse date: prefer Date header; fallback to internalDate (epoch ms)
        received_at = None
        date_header = headers_map.get("date")
        if date_header:
            try:
                parsed_tuple = email.utils.parsedate_to_datetime(date_header)
                if parsed_tuple:
                    received_at = parsed_tuple.astimezone(timezone.utc)
            except Exception:
                pass

        if not received_at and raw_msg.get("internalDate"):
            try:
                epoch_sec = int(raw_msg["internalDate"]) / 1000.0
                received_at = datetime.fromtimestamp(epoch_sec, tz=timezone.utc)
            except Exception:
                pass

        if not received_at:
            received_at = datetime.now(timezone.utc)

        # Extract text and html bodies from MIME parts
        plain_parts: List[str] = []
        html_parts: List[str] = []
        cls._extract_parts(payload, plain_parts, html_parts)

        plain_text = "\n".join(plain_parts).strip()
        html_text = "\n".join(html_parts).strip()

        # If plain text is empty or sparse, clean from HTML
        if html_text and (not plain_text or len(plain_text) < 50):
            extracted_from_html = cls.clean_html(html_text)
            if extracted_from_html:
                plain_text = extracted_from_html

        clean_text = cls.clean_and_truncate_text(plain_text)

        return NormalizedEmail(
            message_id=message_id,
            thread_id=thread_id,
            subject=subject,
            sender=sender_raw,
            sender_email=sender_email,
            sender_name=sender_name,
            received_at=received_at,
            snippet=snippet[:500],
            clean_text=clean_text,
            html_content=html_text,
            raw_headers=headers_map,
        )

    @classmethod
    def _extract_parts(
        cls,
        part: Dict[str, Any],
        plain_parts: List[str],
        html_parts: List[str],
    ):
        mime_type = part.get("mimeType", "").lower()
        body = part.get("body", {})
        data = body.get("data")

        if data:
            try:
                # Gmail returns URL-safe base64 encoded string
                decoded_bytes = base64.urlsafe_b64decode(data.encode("utf-8"))
                text = decoded_bytes.decode("utf-8", errors="replace")
                if mime_type == "text/plain":
                    plain_parts.append(text)
                elif mime_type == "text/html":
                    html_parts.append(text)
            except Exception as exc:
                logger.debug("Failed decoding body part: %s", exc)

        for subpart in part.get("parts", []):
            cls._extract_parts(subpart, plain_parts, html_parts)

    @staticmethod
    def clean_html(html_str: str) -> str:
        """Strip tags, styles, scripts, and convert HTML to readable plain text."""
        if not html_str:
            return ""
        try:
            soup = BeautifulSoup(html_str, "html.parser")
            for tag in soup(["script", "style", "head", "meta", "link", "noscript", "svg"]):
                tag.decompose()
            text = soup.get_text(separator="\n")
            return text
        except Exception as exc:
            logger.debug("BeautifulSoup HTML clean error: %s", exc)
            # Basic regex fallback
            clean = re.sub(r"<[^>]+>", " ", html_str)
            return html.unescape(clean)

    @classmethod
    def clean_and_truncate_text(cls, text: str, max_chars: int = 15000) -> str:
        """Normalize line breaks, strip quote replies and limit length."""
        if not text:
            return ""

        # Normalize carriage returns and unescape entities
        text = html.unescape(text)
        text = text.replace("\r\n", "\n").replace("\r", "\n")

        # Strip lines with quotes prefix '>'
        cleaned_lines = []
        for line in text.split("\n"):
            stripped = line.strip()
            if stripped.startswith(">"):
                continue
            cleaned_lines.append(line)
        text = "\n".join(cleaned_lines)

        # Strip standard quoted reply headers and footer sections
        for pattern in QUOTED_REPLY_PATTERNS:
            match = pattern.search(text)
            if match:
                text = text[:match.start()]

        # Collapse multiple empty lines
        text = re.sub(r"\n{3,}", "\n\n", text).strip()

        return text[:max_chars]

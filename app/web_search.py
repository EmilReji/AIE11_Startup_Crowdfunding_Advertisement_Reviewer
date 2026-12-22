from enum import StrEnum
from urllib.parse import urlsplit

import httpx
from langchain_core.tools import tool

from .schemas import WebSource

PUBLISHERS = {"sec.gov": "SEC", "finra.org": "FINRA"}


class Topic(StrEnum):
    VIDEO = "Rule 204 video advertising interpretation 204.02"
    ADVERTISING = "offering terms advertising notices social media Rule 204"
    PRE_FILING = "testing the waters solicitation of interest disclosures Rule 206"
    PROMOTION = "promoters compensation disclosure Rule 205"
    FILING = "Form C filing disclosures material changes"
    LIMITS = "issuer offering limits and investor limits"
    CANCELLATION = "cancellation commitments refunds"
    RESALE = "transfer restrictions resale securities"
    PORTALS = "funding portals intermediary registration communications"
    ELIGIBILITY = "issuer eligibility exemptions"
    FRAUD = "misleading statements projections antifraud"
    UPDATES = "latest amendments compliance guidance"


def publisher(url):
    try:
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or parts.username is not None
            or parts.port not in (None, 443)
            or "\\" in url
            or not parts.hostname
            or not parts.hostname.isascii()
        ):
            return None
        for domain, name in PUBLISHERS.items():
            if parts.hostname == domain or parts.hostname.endswith("." + domain):
                return name
    except ValueError:
        return None
    return None


def create_web_tool(key: str, client: httpx.Client):
    @tool(response_format="content_and_artifact")
    def search_regulatory_guidance(topic: Topic) -> tuple[str, list[WebSource]]:
        """Look up SEC or FINRA supplementary guidance, interpretations or updates. Select one public topic."""
        response = client.post(
            "https://api.tavily.com/search",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "query": f"Regulation Crowdfunding {Topic(topic).value}",
                "include_domains": list(PUBLISHERS),
                "max_results": 3,
                "search_depth": "basic",
            },
            timeout=8,
            follow_redirects=False,
        )
        response.raise_for_status()
        sources = {}
        for item in response.json()["results"][:3]:
            url = item.get("url", "")
            name = publisher(url) if isinstance(url, str) else None
            excerpt = (item.get("content") or "").strip()[:1200]
            if name and excerpt and len(url) <= 1000:
                sources[url] = WebSource(
                    url=url,
                    publisher=name,
                    title=(item.get("title") or name)[:180],
                    excerpt=excerpt,
                )
        content = "\n".join(s.model_dump_json() for s in sources.values())
        return content or "No approved guidance found.", list(sources.values())

    return search_regulatory_guidance

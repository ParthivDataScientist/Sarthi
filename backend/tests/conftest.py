"""Shared pytest fixtures and HTML fixtures for SAARTHI extraction engine tests."""

from __future__ import annotations

import pytest

SAMPLE_ARTICLE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Global Bromine Supply Tightens in Q4 - Chemical Market Daily</title>
  <link rel="canonical" href="https://news.example.com/markets/bromine-supply-q4?utm_source=rss">
  <meta property="og:title" content="OG Bromine Supply Tightens">
  <meta property="og:site_name" content="Chemical Market Daily">
  <meta name="description" content="Fallback HTML description.">
  <meta name="keywords" content="bromine, specialty chemicals, supply chain">
  <script type="application/ld+json">
  {
    "@context": "https://schema.org",
    "@type": "NewsArticle",
    "headline": "Global Bromine Supply Tightens in Q4",
    "description": "Industrial producers report temporary maintenance shutdowns affecting spot availability.",
    "author": [{"@type": "Person", "name": "Priya Nair"}, {"@type": "Person", "name": "David Chen"}],
    "datePublished": "2026-12-01T08:30:00Z",
    "dateModified": "2026-12-02T11:15:00Z",
    "inLanguage": "en-US",
    "keywords": ["bromine", "supply chain", "maintenance"],
    "publisher": {"@type": "Organization", "name": "Chemical Market Daily"}
  }
  </script>
</head>
<body>
  <nav><a href="/">Home</a><a href="/markets">Markets</a><a href="/login">Login</a></nav>
  <article>
    <h1>Global Bromine Supply Tightens in Q4</h1>
    <p>Global bromine supply has tightened noticeably during the fourth quarter after scheduled maintenance shutdowns reduced output across two major coastal facilities. Spot buyers in flame-retardant and agrochemical markets have begun securing alternative allocations ahead of winter restocking cycles.</p>
    <h2>Regional Capacity Constraints</h2>
    <p>Analysts tracking industrial chemical shipments note that inventory buffers entered December below five-year seasonal averages. Logistics operators also cited longer vessel turnaround times at key export terminals, amplifying short-term delivery delays for contract customers.</p>
    <ul>
      <li>Coastal plants reduced utilization rates by an estimated 15 percent.</li>
      <li>Contract prices remained stable while spot premiums edged higher.</li>
    </ul>
    <figure>
      <img src="/images/bromine-plant.jpg" alt="Industrial processing facility">
      <figcaption>Coastal chemical production terminal during Q4 maintenance.</figcaption>
    </figure>
    <p>Producers expect full operating rates to return early next quarter once inspection approvals conclude, easing tightness across downstream specialty chemical value chains.</p>
  </article>
  <footer>Copyright 2026 Chemical Market Daily. All rights reserved.</footer>
</body>
</html>
"""

UPDATED_ARTICLE_HTML = SAMPLE_ARTICLE_HTML.replace(
    "Producers expect full operating rates to return early next quarter once inspection approvals conclude, easing tightness across downstream specialty chemical value chains.",
    "Update: Operators now confirm that full operating rates resumed two weeks ahead of schedule following accelerated regulatory inspections, restoring normal contract shipments across specialty chemical markets.",
)

JS_SHELL_HTML = """<!DOCTYPE html>
<html lang="en">
<head><title>Loading...</title><script src="/a.js"></script><script src="/b.js"></script><script src="/c.js"></script></head>
<body><div id="root"></div></body>
</html>
"""


@pytest.fixture
def sample_html() -> str:
    return SAMPLE_ARTICLE_HTML


@pytest.fixture
def updated_html() -> str:
    return UPDATED_ARTICLE_HTML


@pytest.fixture
def js_shell_html() -> str:
    return JS_SHELL_HTML

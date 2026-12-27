#!/usr/bin/env python3
import html
import json
import os
import re
import smtplib
import ssl
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

STATE_DIR = Path("state")
STATE_FILE = STATE_DIR / "seen.json"
RUN_FILE = STATE_DIR / "last_run.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; VeilleEmploiCI/1.0; "
        "+https://github.com/)"
    )
}

SESSION = requests.Session()
RETRIES = Retry(
    total=3,
    backoff_factor=1,
    status_forcelist=[429, 500, 502, 503, 504],
)
SESSION.mount("https://", HTTPAdapter(max_retries=RETRIES))
SESSION.mount("http://", HTTPAdapter(max_retries=RETRIES))

MOIS = {
    "janvier": "01",
    "février": "02",
    "mars": "03",
    "avril": "04",
    "mai": "05",
    "juin": "06",
    "juillet": "07",
    "août": "08",
    "septembre": "09",
    "octobre": "10",
    "novembre": "11",
    "décembre": "12",
}


def fetch(url, params=None):
    response = SESSION.get(
        url,
        params=params,
        headers=HEADERS,
        timeout=30,
    )
    response.raise_for_status()
    return response


def clean(value):
    return re.sub(r"\s+", " ", value or "").strip()


def canonical_url(url):
    parts = urlsplit(url)
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def text_lines(card):
    return [
        clean(line)
        for line in card.get_text("\n", strip=True).splitlines()
        if clean(line)
    ]


def card_for(link, marker=None):
    node = link.parent if link.parent else link

    for _ in range(8):
        if node is None:
            break

        text = clean(node.get_text(" ", strip=True))

        if marker:
            if marker in text and len(text) <= 2500:
                return node
        elif 20 <= len(text) <= 1500:
            return node

        node = node.parent

    return link.parent if link.parent else link


def extract_french_date(text):
    match = re.search(
        r"(\d{1,2})\s+"
        r"(janvier|février|mars|avril|mai|juin|juillet|août|"
        r"septembre|octobre|novembre|décembre)"
        r"\s+(\d{4})",
        text,
        re.IGNORECASE,
    )

    if not match:
        return ""

    day = int(match.group(1))
    month = MOIS[match.group(2).lower()]
    year = match.group(3)
    return f"{year}-{month}-{day:02d}"


def add_job(
    jobs,
    url,
    title,
    company="",
    source="",
    deadline="",
    published="",
):
    url = canonical_url(url)

    if not url:
        return

    if any(job["url"] == url for job in jobs):
        return

    jobs.append(
        {
            "url": url,
            "title": clean(title) or "Offre d'emploi",
            "company": clean(company),
            "source": source,
            "deadline": clean(deadline),
            "published": clean(published),
        }
    )


def scrape_novojob():
    jobs = []
    base = "https://www.novojob.com/cote-d-ivoire/offres-d-emploi"

    for page in range(1, 4):
        url = base if page == 1 else f"{base}?page={page}"
        soup = BeautifulSoup(fetch(url).text, "html.parser")
        found = 0

        for link in soup.select("a[href]"):
            href = urljoin(url, link["href"])

            if "novojob.com" not in urlsplit(href).netloc:
                continue

            if "/offre-d-emploi/" not in href:
                continue

            card = card_for(link)
            card_text = clean(card.get_text(" ", strip=True))

            if not card_text:
                continue

            lines = text_lines(card)
            title = clean(link.get_text(" ", strip=True))
            title = title or clean(link.get("title", ""))
            title = title or (lines[0] if lines else "")
            company = lines[1] if len(lines) > 1 else ""

            add_job(
                jobs,
                href,
                title,
                company,
                "Novojob",
                published=extract_french_date(card_text),
            )
            found += 1

        if found == 0:
            break

    return jobs


def scrape_projobivoire():
    jobs = []
    base = "https://projobivoire.com/jobs"

    for page in range(1, 4):
        url = base if page == 1 else f"{base}/page/{page}/"
        soup = BeautifulSoup(fetch(url).text, "html.parser")
        found = 0

        for link in soup.select("a[href]"):
            href = urljoin(url, link["href"])

            if "projobivoire.com" not in urlsplit(href).netloc:
                continue

            path = urlsplit(href).path

            if "/jobs/" not in path:
                continue

            if "/jobs/page/" in path:
                continue

            if path.rstrip("/") == "/jobs":
                continue

            card = card_for(link)
            card_text = clean(card.get_text(" ", strip=True))
            lines = text_lines(card)

            title = clean(link.get_text(" ", strip=True))
            title = title or (lines[0] if lines else "")
            company = lines[1] if len(lines) > 1 else ""

            deadline_match = re.search(
                r"Jusqu['’]au\s+\*{0,2}(\d{1,2}/\d{1,2}/\d{4})",
                card_text,
                re.IGNORECASE,
            )

            add_job(
                jobs,
                href,
                title,
                company,
                "Projobivoire",
                deadline=deadline_match.group(1) if deadline_match else "",
            )
            found += 1

        if found == 0:
            break

    return jobs


def scrape_emploici():
    jobs = []
    base = "https://emploici.net/public/offres"

    for page in range(1, 4):
        url = base if page == 1 else f"{base}?page={page}"
        soup = BeautifulSoup(fetch(url).text, "html.parser")
        found = 0

        for link in soup.select("a[href]"):
            label = clean(link.get_text(" ", strip=True)).lower()

            if "voir le détail" not in label and "voir le detail" not in label:
                continue

            href = urljoin(url, link["href"])

            if "emploici.net" not in urlsplit(href).netloc:
                continue

            card = card_for(link, marker="Date limite")
            card_text = clean(card.get_text(" ", strip=True))
            lines = text_lines(card)

            title = lines[0] if lines else ""
            company = lines[1] if len(lines) > 1 else ""

            deadline_match = re.search(
                r"Date limite le\s+(\d{2}/\d{2}/\d{4})",
                card_text,
                re.IGNORECASE,
            )

            add_job(
                jobs,
                href,
                title,
                company,
                "Emploici",
                deadline=deadline_match.group(1) if deadline_match else "",
            )
            found += 1

        if found == 0:
            break

    return jobs


def scrape_yop():
    jobs = []
    endpoint = "https://yop.l-frii.com/wp-json/wp/v2/posts"

    for term in ("recrutement", "recrute", "offre emploi"):
        data = fetch(
            endpoint,
            params={
                "search": term,
                "per_page": 20,
                "_fields": "date,date_gmt,link,title,excerpt,content",
            },
        ).json()

        for item in data:
            title = clean(
                BeautifulSoup(
                    item.get("title", {}).get("rendered", ""),
                    "html.parser",
                ).get_text(" ")
            )

            content = BeautifulSoup(
                item.get("content", {}).get("rendered", ""),
                "html.parser",
            ).get_text(" ")

            text_to_check = f"{title} {content[:1200]}"

            if not re.search(
                r"\b(recrutement|recrute|recrutent|recrutons|"
                r"offres? d['’]emploi|stage)\b",
                text_to_check,
                re.IGNORECASE,
            ):
                continue

            add_job(
                jobs,
                item["link"],
                title,
                "",
                "YOP L-FRII",
                published=item.get("date_gmt", ""),
            )

    return jobs


SCRAPERS = [
    ("Novojob", scrape_novojob),
    ("Projobivoire", scrape_projobivoire),
    ("Emploici", scrape_emploici),
    ("YOP L-FRII", scrape_yop),
]


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))

    return {
        "urls": [],
        "initialized": False,
    }


def save_state(state):
    STATE_DIR.mkdir(parents=True, exist_ok=True)

    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    RUN_FILE.write_text(
        json.dumps(
            {
                "last_run_utc": datetime.now(timezone.utc).isoformat(),
                "seen_count": len(state.get("urls", [])),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def is_expired(job):
    deadline = job.get("deadline", "")

    if not deadline:
        return False

    try:
        deadline_date = datetime.strptime(deadline, "%d/%m/%Y").date()
    except ValueError:
        return False

    return deadline_date < datetime.now(timezone.utc).date()


def send_email(jobs, errors):
    host = os.getenv("SMTP_HOST", "smtp.gmail.com")
    port = int(os.getenv("SMTP_PORT", "465"))
    user = os.environ["SMTP_USER"]
    password = os.environ["SMTP_PASSWORD"]
    sender = os.getenv("EMAIL_FROM", user)

    recipients = [
        address.strip()
        for address in os.environ["EMAIL_TO"].split(",")
        if address.strip()
    ]

    now = datetime.now(timezone.utc)
    count = len(jobs)

    if count:
        subject = (
            f"{count} nouvelle(s) offre(s) en Côte d'Ivoire "
            f"- {now:%d/%m/%Y}"
        )
    else:
        subject = (
            f"Aucune nouvelle offre - Côte d'Ivoire "
            f"- {now:%d/%m/%Y}"
        )

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = ", ".join(recipients)

    plain_lines = [
        f"Nouvelles offres détectées : {count}",
        "",
    ]

    if not jobs:
        plain_lines.append("Aucune nouvelle offre détectée.")

    for job in jobs:
        plain_lines.append(f"- {job['title']}")
        plain_lines.append(
            f"  {job['company']} | {job['source']} | {job['url']}"
        )

        if job["deadline"]:
            plain_lines.append(f"  Date limite : {job['deadline']}")

    if errors:
        plain_lines.extend(["", "Avertissements :"])
        plain_lines.extend(f"- {error}" for error in errors)

    message.set_content("\n".join(plain_lines))

    items = []

    for job in jobs:
        deadline = ""

        if job["deadline"]:
            deadline = (
                f" — Date limite : {html.escape(job['deadline'])}"
            )

        items.append(
            '<li style="margin-bottom:14px">'
            f'<a href="{html.escape(job["url"], quote=True)}">'
            f'{html.escape(job["title"])}</a><br>'
            f'<span style="color:#555">'
            f'{html.escape(job["company"])} · '
            f'{html.escape(job["source"])}{deadline}</span>'
            "</li>"
        )

    warning = ""

    if errors:
        warning = (
            "<p><strong>Avertissements :</strong> "
            + "; ".join(html.escape(error) for error in errors)
            + "</p>"
        )

    html_body = f"""
    <html>
      <body style="font-family:Arial,sans-serif;color:#222">
        <h2>{count} nouvelle(s) offre(s) en Côte d'Ivoire</h2>
        <p>Vérification du {now:%d/%m/%Y à %H:%M} GMT.</p>
        {warning}
        <ul>
          {''.join(items) or '<li>Aucune nouvelle offre détectée.</li>'}
        </ul>
        <p style="font-size:12px;color:#777">
          Vérifie la date limite et les conditions avant de postuler.
        </p>
      </body>
    </html>
    """

    message.add_alternative(html_body, subtype="html")

    context = ssl.create_default_context()

    if port == 465:
        with smtplib.SMTP_SSL(
            host,
            port,
            context=context,
            timeout=30,
        ) as server:
            server.login(user, password)
            server.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=30) as server:
            server.starttls(context=context)
            server.login(user, password)
            server.send_message(message)


def main():
    state = load_state()
    seen = set(state.get("urls", []))

    all_jobs = []
    errors = []

    for source_name, scraper in SCRAPERS:
        try:
            all_jobs.extend(scraper())
        except Exception as exc:
            errors.append(f"{source_name}: {exc}")

    fresh_jobs = []

    for job in all_jobs:
        if job["url"] in seen:
            continue

        if any(
            existing["url"] == job["url"]
            for existing in fresh_jobs
        ):
            continue

        if is_expired(job):
            continue

        fresh_jobs.append(job)

    fresh_jobs.sort(
        key=lambda job: job.get("published") or "",
        reverse=True,
    )

    send_empty = (
        os.getenv("SEND_EMPTY", "false").lower() == "true"
    )

    if fresh_jobs or send_empty:
        send_email(fresh_jobs, errors)

    for job in all_jobs:
        seen.add(job["url"])

    new_state = {
        "urls": sorted(seen),
        "initialized": True,
        "last_run_utc": datetime.now(timezone.utc).isoformat(),
    }

    save_state(new_state)

    print(
        f"{len(fresh_jobs)} nouvelle(s) offre(s); "
        f"{len(seen)} URL(s) suivie(s); "
        f"{len(errors)} erreur(s) de source."
    )


if __name__ == "__main__":
    main()

import json
import logging
import os
import smtplib
from dataclasses import dataclass, asdict
from datetime import datetime, timezone, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from io import BytesIO
from pathlib import Path
from typing import List
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

KST = timezone(timedelta(hours=9))
STATE_PATH = Path(os.getenv("STATE_PATH", "state/seen_reports.json"))
REQUEST_TIMEOUT = 20
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}


@dataclass
class ReportItem:
    source: str
    title: str
    url: str
    published_at: str = ""
    snippet: str = ""
    summary: str = ""


def load_seen_urls(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return set(data.get("seen_urls", []))
    except Exception as exc:
        logger.warning("Failed to read state file %s: %s", path, exc)
        return set()


def save_seen_urls(path: Path, seen_urls: set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Keep the latest 2,000 URLs to prevent unbounded growth
    trimmed = sorted(seen_urls)[-2000:]
    payload = {
        "updated_at": datetime.now(KST).isoformat(),
        "seen_urls": trimmed,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def fetch_html(url: str, use_playwright: bool = False) -> str:
    if not use_playwright:
        resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or "utf-8"
        return resp.text

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(user_agent=HEADERS["User-Agent"])
        page.goto(url, wait_until="networkidle", timeout=30000)
        html = page.content()
        browser.close()
        return html


def extract_pdf_text(pdf_url: str, max_pages: int = 4) -> str:
    try:
        resp = requests.get(pdf_url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        if "pdf" not in resp.headers.get("Content-Type", "").lower() and not pdf_url.lower().endswith(".pdf"):
            return ""
        reader = PdfReader(BytesIO(resp.content))
        chunks = []
        for page in reader.pages[:max_pages]:
            text = page.extract_text() or ""
            if text.strip():
                chunks.append(text.strip())
        return "\n".join(chunks)[:6000]
    except Exception as exc:
        logger.debug("PDF extraction skipped for %s: %s", pdf_url, exc)
        return ""


def fetch_bok_reports() -> List[ReportItem]:
    """한국은행 BOK 이슈노트 (JS 렌더링 대응 위해 Playwright 사용)."""
    base_url = "https://www.bok.or.kr/portal/singl/newsData/list.do?menuNo=200433"
    items: List[ReportItem] = []
    try:
        html = fetch_html(base_url, use_playwright=True)
        soup = BeautifulSoup(html, "lxml")
        for row in soup.select("div.bd-line ul li, table tbody tr")[:10]:
            link_tag = row.select_one("a[href]")
            if not link_tag:
                continue
            title = link_tag.get_text(" ", strip=True)
            href = urljoin(base_url, link_tag["href"])
            date_el = row.select_one(".date, .data-info, td:last-child")
            pub_date = date_el.get_text(" ", strip=True) if date_el else ""
            if title and "1999.01.01" not in pub_date:
                items.append(
                    ReportItem(
                        source="한국은행 (BOK)",
                        title=title,
                        url=href,
                        published_at=pub_date,
                    )
                )
    except Exception as exc:
        logger.error("BOK fetch error: %s", exc)
    return items


def fetch_kcmi_reports() -> List[ReportItem]:
    """자본시장연구원 자본시장포커스 및 발간물."""
    base_url = "https://www.kcmi.re.kr/publications/publications_list"
    items: List[ReportItem] = []
    try:
        html = fetch_html(base_url, use_playwright=False)
        soup = BeautifulSoup(html, "lxml")
        for card in soup.select("a[href*='pub_detail'], .board_list li, .pub_list li")[:12]:
            link_tag = card if card.name == "a" else card.select_one("a[href]")
            if not link_tag:
                continue
            title = link_tag.get_text(" ", strip=True)
            href = urljoin(base_url, link_tag["href"])
            if len(title) < 5:
                continue
            items.append(
                ReportItem(
                    source="자본시장연구원 (KCMI)",
                    title=title,
                    url=href,
                )
            )
    except Exception as exc:
        logger.error("KCMI fetch error: %s", exc)
    return items


def fetch_krx_reports() -> List[ReportItem]:
    """한국거래소 증권·파생상품연구센터 연구 보고서."""
    base_url = "https://krxrnd.krx.co.kr/board/RND02010100/bbs"
    items: List[ReportItem] = []
    try:
        html = fetch_html(base_url, use_playwright=False)
        soup = BeautifulSoup(html, "lxml")
        for tr in soup.select("table tbody tr")[:10]:
            cols = [td.get_text(" ", strip=True) for td in tr.select("td")]
            link_tag = tr.select_one("a[href]")
            if not link_tag or len(cols) < 4:
                continue
            title = link_tag.get_text(" ", strip=True)
            href = urljoin(base_url, link_tag["href"])
            pub_date = cols[4] if len(cols) > 4 else ""
            items.append(
                ReportItem(
                    source="한국거래소 (KRX)",
                    title=title,
                    url=href,
                    published_at=pub_date,
                )
            )
    except Exception as exc:
        logger.error("KRX fetch error: %s", exc)
    return items


def fetch_ksd_reports() -> List[ReportItem]:
    """한국예탁결제원 보도자료/이슈 (환경변수 KSD_BOARD_URL로 커스터마이징 가능)."""
    base_url = os.getenv(
        "KSD_BOARD_URL",
        "https://www.kif.re.kr/KIF/publication/reportlist.aspx?nodeid=402",
    )
    items: List[ReportItem] = []
    try:
        html = fetch_html(base_url, use_playwright=False)
        soup = BeautifulSoup(html, "lxml")
        for tr in soup.select("table tbody tr, .board-list li")[:15]:
            row_text = tr.get_text(" ", strip=True)
            if "kif.re.kr" in base_url and "예탁결제원" not in row_text:
                continue
            link_tag = tr.select_one("a[href]")
            if not link_tag:
                continue
            title = link_tag.get_text(" ", strip=True)
            href = urljoin(base_url, link_tag["href"])
            items.append(
                ReportItem(
                    source="한국예탁결제원 (KSD)",
                    title=title,
                    url=href,
                )
            )
    except Exception as exc:
        logger.error("KSD fetch error: %s", exc)
    return items


def summarize_with_gemini(item: ReportItem) -> str:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return item.snippet or "요약 생략 (GEMINI_API_KEY 미설정)"

    try:
        from google import genai

        client = genai.Client(api_key=api_key)
        model_name = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
        context_text = item.snippet or extract_pdf_text(item.url)
        prompt = (
            "다음 금융·자본시장 보고서/보도자료의 핵심 내용을 한국어 3줄 이내의 "
            "간결한 개조식으로 요약해 주세요. 투자·정책 시사점이 있다면 포함하세요.\n\n"
            f"- 기관: {item.source}\n"
            f"- 제목: {item.title}\n"
            f"- URL: {item.url}\n"
            f"- 본문 발췌:\n{context_text[:4000]}"
        )
        response = client.models.generate_content(model=model_name, contents=prompt)
        return (response.text or "").strip()
    except Exception as exc:
        logger.warning("Gemini summarization failed for %s: %s", item.title, exc)
        return item.snippet or "요약 생성 중 오류가 발생해 원문 링크를 확인해 주세요."


def build_email_html(reports: List[ReportItem], run_date: str) -> str:
    if not reports:
        return (
            f"<h2>[{run_date}] 금융·자본시장 일일 리포트 브리핑</h2>"
            "<p>금일 새롭게 게시된 4개 기관 보고서가 없습니다.</p>"
        )

    cards = []
    for r in reports:
        summary_html = r.summary.replace("\n", "<br>")
        date_badge = f" ({r.published_at})" if r.published_at else ""
        cards.append(
            f"""
            <div style="margin-bottom:18px;padding:14px;border:1px solid #e0e0e0;border-radius:8px;">
              <div style="font-size:12px;color:#1a73e8;font-weight:600;">{r.source}{date_badge}</div>
              <div style="font-size:16px;font-weight:700;margin:6px 0;">
                <a href="{r.url}" style="color:#111;text-decoration:none;">{r.title}</a>
              </div>
              <div style="font-size:14px;color:#333;line-height:1.55;">{summary_html}</div>
              <div style="margin-top:8px;font-size:12px;">
                <a href="{r.url}">원문 바로가기 →</a>
              </div>
            </div>
            """
        )

    return f"""
    <html>
      <body style="font-family:Apple SD Gothic Neo,Malgun Gothic,sans-serif;max-width:720px;margin:0 auto;padding:16px;">
        <h2 style="border-bottom:2px solid #1a73e8;padding-bottom:8px;">
          [{run_date}] 금융·자본시장 일일 이슈 브리핑 ({len(reports)}건)
        </h2>
        {''.join(cards)}
        <p style="font-size:12px;color:#777;margin-top:24px;">
          본 메일은 GitHub Actions 자동화 파이프라인에 의해 발송되었습니다.
        </p>
      </body>
    </html>
    """


def send_email(subject: str, html_body: str) -> None:
    smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com")
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    sender = os.environ["EMAIL_SENDER"]
    password = os.environ["EMAIL_PASSWORD"]
    recipient = os.environ["EMAIL_RECIPIENT"]

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = recipient
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    with smtplib.SMTP(smtp_host, smtp_port) as server:
        server.starttls()
        server.login(sender, password)
        server.sendmail(sender, [r.strip() for r in recipient.split(",")], msg.as_string())
    logger.info("Email sent to %s", recipient)


def main() -> None:
    seen_urls = load_seen_urls(STATE_PATH)
    collected: List[ReportItem] = []

    for fetcher in (fetch_bok_reports, fetch_kcmi_reports, fetch_krx_reports, fetch_ksd_reports):
        collected.extend(fetcher())

    new_reports = [item for item in collected if item.url not in seen_urls]
    logger.info("Collected %d total items, %d new items.", len(collected), len(new_reports))

    max_items = int(os.getenv("MAX_ITEMS_PER_DAY", "15"))
    target_reports = new_reports[:max_items]

    for item in target_reports:
        item.summary = summarize_with_gemini(item)
        seen_urls.add(item.url)

    run_date = datetime.now(KST).strftime("%Y-%m-%d")
    send_when_empty = os.getenv("SEND_WHEN_EMPTY", "false").lower() == "true"

    if not target_reports and not send_when_empty:
        logger.info("No new reports today and SEND_WHEN_EMPTY=false. Skipping email.")
        return

    html_body = build_email_html(target_reports, run_date)
    subject = f"[금융 브리핑 {run_date}] 4개 유관기관 신규 보고서 ({len(target_reports)}건)"

    if os.getenv("DRY_RUN", "false").lower() == "true":
        logger.info(
            "DRY_RUN=true: skipping SMTP send. Preview:\n%s",
            json.dumps([asdict(r) for r in target_reports], ensure_ascii=False, indent=2),
        )
    else:
        send_email(subject, html_body)
        save_seen_urls(STATE_PATH, seen_urls)


if __name__ == "__main__":
    main()

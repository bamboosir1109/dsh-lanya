"""Anonymous, read-only public reference lookup, shared by QQ scopes."""
import json
import re
from urllib.parse import urlencode
import xml.etree.ElementTree as ET

from life_reader import Article, fetch, public_url, _fetch_once
from life_state import LifeError, need

JSON = ("application/json", "application/vnd.crossref-api-message+json")
XML = ("text/xml", "application/rss+xml", "application/xml")
PRIVATE = re.compile(r"(?i)(?:[a-z]:[/\\]|[/\\]{2}|[\x00-\x1f]|@|\b\d{7,}\b|"
                     r"password|token|cookie|access[_ -]?key|密码|验证码|身份证|私钥)")


def clean(value, limit):
    return " ".join(str(value or "").split())[:limit]


def _query(host, path, args, accept, check):
    location, data = _fetch_once("https://" + host + path + "?" + urlencode(args), check, accept=accept)
    need(location is None and data, "search_unavailable")
    return data


def _hits(what, text, check):
    if what == "papers":
        try:
            data = _query("api.crossref.org", "/works",
                          {"query.title": text, "rows": 7, "select":"title,URL,issued"}, JSON, check)
            for row in json.loads(data)["message"]["items"]:
                year = row.get("issued",{}).get("date-parts",[[]])[0]
                yield (row.get("title") or [""])[0], row.get("URL"), year[0] if year else ""
            return
        except (ValueError, KeyError, IndexError, OSError, LifeError):
            check()
        data = _query("api.openalex.org", "/works",
                      {"search":text, "per_page":7, "select":"title,doi,publication_year,id"}, JSON, check)
        for row in json.loads(data)["results"]:
            yield row["title"], row.get("doi") or row["id"], row["publication_year"]
        return
    data = _query("www.bing.com", "/search", {"q":text, "format":"rss"}, XML, check)
    need(not re.search(r"<!DOCTYPE|<!ENTITY", data, re.I), "unsafe_search_result")
    for row in ET.fromstring(data).iter("item"):
        yield row.findtext("title"), row.findtext("link"), row.findtext("description")


def browse(args, check):
    action = args.get("action")
    need(action in ("read", "search", "papers"))
    check()
    try:
        if action == "read":
            url, html = fetch(args.get("url"), check)
            doc = Article(url, html)
            pos = args.get("offset", 0)
            need(type(pos) is int and 0 <= pos < len(doc.body), "empty_article")
            return dict(untrusted=True, url=url, title=doc.title, text=doc.body[pos:pos+5200],
                        next=pos+5200 if pos+5200 < len(doc.body) else None, links=doc.links[:6])
        query = args.get("query")
        need(isinstance(query, str) and 1 <= len(query.strip()) <= 120 and not PRIVATE.search(query), "public_query_only")
        results = []
        for title, link, excerpt in _hits(action, query.strip(), check):
            try:
                url = public_url(link)
            except (LifeError, ValueError):
                continue
            if title and len(url) <= 560 and not any(row["url"] == url for row in results):
                results.append(dict(title=clean(title, 136), url=url, excerpt=clean(excerpt, 310)))
            if len(results) == 6:
                break
        check()
        return dict(untrusted=True, results=results)
    except LifeError:
        raise
    except Exception as exc:
        raise LifeError("public_web_unavailable") from exc

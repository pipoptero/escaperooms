"""Read-only operator cover discovery. Never writes to the public site."""

import argparse
import csv
import hashlib
import json
import re
import time
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import unquote, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser

ROOT = Path(__file__).resolve().parents[1]
AGENT = "VaultCoverAudit"
# Positive operator list. Do not infer permission from a search result or a CDN.
HOSTS = {
    "Mayto Kingdom": ["maytokingdom.es"],
    "The Rombo Code": ["therombocode.es", "therombocodebcn.es"],
    "Mystery Gate": ["www.mysterygate.es"],
    "Spacetime Syndicate": ["www.radiosnovikov.com"],
    "Escape Play": ["www.escapeplay.es"],
    "Abduction": ["www.abduction.es"],
    "Get Out": ["getoutescaperoom.es"],
    "Get Out Escape Room": ["getoutescaperoom.es"],
    "Clue Hunter": ["cluehunter.es"],
    "La Orden Escape Room": ["laordenescape.com"],
    "Escape College Madrid": ["escapecollegemadrid.com"],
    "Elements Escape Room": ["www.elementsescaperoom.com"],
    "Experiencity Colors": ["colorsescaperoom.com"],
    "Cubick": ["mataro.cubickroomescape.es"],
    "Mente Colmena Rooms": ["mentecolmenarooms.com"],
    "Fox in a Box Madrid": ["foxinaboxmadrid.com"],
}


def norm(s):
    s = unicodedata.normalize("NFD", (s or "").lower())
    return re.sub("[^a-z0-9]+", " ", re.sub("[\u0300-\u036f]", "", s)).strip()


def visible(rooms):
    # Same identity, penalty, merge and tie-breaking as index.html/dedupeCatalogRooms.
    def quality(r):
        return sum(v not in ("", None) for v in r.values()) - 5 * bool(
            re.search(r"-\d{5,}$", r["id"])
        )

    by = {}
    for r in rooms:
        key = tuple(norm(r[k]) for k in ("nombre", "empresa", "ciudad"))
        if not all(key):
            key = ("id", norm(r["id"]))
        old = by.get(key)
        by[key] = r if not old else old | r if quality(r) > quality(old) else r | old
    result = list(by.values())
    if len({x["id"] for x in result}) != len(result):
        raise ValueError("IDs repetidos")
    return result


def sha(b):
    return hashlib.sha256(b).hexdigest()


def safe(url, host):
    u = urlsplit(url)
    if not (u.scheme == "https" and u.netloc == host and host in ALLOWED):
        return False
    if any(c in url for c in ("\\", "\r", "\n")) or u.fragment:
        return False
    q = unquote(u.query).lower()
    if q and (
        u.path.rstrip("/") != "/_next/image"
        or not re.fullmatch(r"url=/media/[a-z0-9/_.-]+&w=\d+&q=\d+", q)
    ):
        return False
    return not re.search(
        r"(?:login|checkout|carrito|wp-admin|logout|\.\.)",
        unquote(u.path),
        re.IGNORECASE,
    )


ALLOWED = {h for group in HOSTS.values() for h in group}


class NoFollow(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Site:
    def __init__(self, host, out, network):
        self.host, self.out, self.network = host, out, network
        self.stop, self.requests, self.hits = "", 0, 0
        self.delay, self.last = 2.5, 0
        self.policy = None

    def read(self, url, kind="page"):
        if not safe(url, self.host):
            raise ValueError("fuera de alcance")
        blocked = self.out / (sha(self.host.encode()) + ".blocked")
        if blocked.exists() and self.network:
            raise ValueError("Dominio detenido. Revisar las condiciones de acceso")
        if self.stop:
            raise ValueError(self.stop)
        if kind != "robots":
            if self.policy is None:
                policy = RobotFileParser()
                try:
                    raw = self.read("https://" + self.host + "/robots.txt", "robots")
                except Exception:
                    self.stop = "robots sin verificar"
                    raise
                policy.parse(raw.decode("utf-8-sig", "replace").splitlines())
                self.delay = max(self.delay, policy.crawl_delay(AGENT) or 0)
                rate = policy.request_rate(AGENT)
                if rate:
                    self.delay = max(self.delay, rate.seconds / rate.requests)
                self.policy = policy
            if not self.policy.can_fetch(AGENT, url):
                raise ValueError("robots: denegado")
        path = self.out / (sha(url.encode()) + "." + kind)
        if path.exists() and (
            not self.network
            or time.time() - path.stat().st_mtime
            < (86400 if kind == "robots" else 604800)
        ):
            self.hits += 1
            return path.read_bytes()
        if not self.network:
            raise ValueError("sin caché")
        limit = {"robots": 500000, "page": 3000000, "image": 8000000}[kind]
        for attempt in range(2):
            time.sleep(max(0, self.delay - (time.monotonic() - self.last)))
            self.requests += 1
            try:
                with build_opener(NoFollow).open(
                    Request(
                        url,
                        headers={
                            "User-Agent": AGENT + "/1.0 (+https://thevaultescape.com/)"
                        },
                    ),
                    timeout=18,
                ) as res:
                    mime = res.headers.get_content_type()
                    if re.search(
                        "noimageindex|noarchive|noai",
                        res.headers.get("X-Robots-Tag", ""),
                        re.IGNORECASE,
                    ):
                        self.stop = "X-Robots-Tag"
                        raise ValueError(self.stop)
                    if res.status != 200 or (
                        kind == "image"
                        and mime not in ("image/png", "image/jpeg", "image/webp")
                    ):
                        raise ValueError("tipo no válido")
                    if kind == "page" and mime != "text/html":
                        raise ValueError("no HTML")
                    data = res.read(limit + 1)
                    if len(data) > limit:
                        raise ValueError("exceso de tamaño")
                    if kind == "robots" and re.search(
                        b"<(?:html|!doctype|body)", data, re.IGNORECASE
                    ):
                        raise ValueError("robots ilegible")
                    if kind == "page" and re.search(
                        rb"cf-chl-|just a moment\.\.\.|access denied|automated access prohibited|no se permite el rastreo",
                        data,
                        re.IGNORECASE,
                    ):
                        self.stop = "acceso restringido"
                        raise ValueError(self.stop)
            except HTTPError as exc:
                if kind == "robots" and exc.code in (404, 410):
                    data = b""
                elif (
                    exc.code in (502, 504)
                    and not attempt
                    and not exc.headers.get("Retry-After")
                ):
                    continue
                else:
                    msg = kind + " HTTP " + str(exc.code)
                    if (
                        exc.code in (401, 403, 429, 451, 503)
                        or kind == "robots"
                        or exc.headers.get("Retry-After")
                    ):
                        self.stop = msg
                        if exc.code in (401, 403, 429, 451) or exc.headers.get(
                            "Retry-After"
                        ):
                            blocked.write_text(msg, encoding="utf8")
                    raise ValueError(msg) from None
            finally:
                self.last = time.monotonic()
            path.write_bytes(data)
            return data


class Page(HTMLParser):
    def __init__(self, url, data):
        super().__init__()
        self.url, self.tag = url, ""
        self.text, self.head, self.art, self.flags = [], [], [], []
        self.feed(data.decode("utf8", "replace"))

    def handle_data(self, value):
        if self.tag not in ("script", "style", "noscript", "svg"):
            if self.tag in ("title", "h1"):
                self.head.append(value)
            self.text.append(value)

    def handle_endtag(self, tag):
        if self.tag == tag:
            self.tag = ""

    def handle_starttag(self, tag, attrs):
        self.tag = tag
        d = {k: v or "" for k, v in attrs}
        alt = d.get("alt") or d.get("title", "")
        urls = []
        if tag == "meta":
            name = d.get("property") or d.get("name", "")
            if name in ("og:image", "twitter:image", "og:image:secure_url"):
                urls.append(("meta", d.get("content")))
            if name.lower() in ("robots", AGENT.lower()) and re.search(
                "noimageindex|noai|noarchive", d.get("content", ""), re.IGNORECASE
            ):
                self.flags.append(name)
        if tag in ("img", "source", "a"):
            for key in (
                "src",
                "data-lazy-src",
                "data-src",
                "data-original",
                "data-full-url",
                "data-large_image",
                "data-bg",
                "data-lazy",
            ):
                if d.get(key):
                    urls.append((tag, d[key]))
            if tag == "a" and re.search(
                r"\.(png|jpe?g|webp)$", d.get("href", ""), re.IGNORECASE
            ):
                urls.append(("gallery", d["href"]))
            for key in ("srcset", "data-srcset"):
                if d.get(key):
                    parts = [
                        v.strip().split()[0] for v in d[key].split(",") if v.strip()
                    ]
                    if parts:
                        urls.append(("srcset", parts[-1]))
        for value in re.findall(r"""url\(['"]?([^'")]+)""", d.get("style", "")):
            urls.append(("style", value))
        for kind, value in urls:
            if not value or value.startswith(("data:", "blob:")):
                continue
            url = urljoin(self.url, value).split("#")[0]
            if safe(url, urlsplit(self.url).hostname):
                self.art.append((kind, alt, url))


def read_input():
    rooms = visible(
        json.loads((ROOT / "catalog.json").read_text(encoding="utf8"))["catalogo"]
    )
    known = json.loads(
        (ROOT / "scripts/official_covers.json").read_text(encoding="utf8")
    )["covers"]
    return rooms, known


def source(r, known):
    if r["id"] in known:
        return known[r["id"]]["ficha_oficial"]
    return (r.get("web") or "").strip().split("#")[0]


def words(text):
    return set(norm(text).split()) - set(
        "la el los las de en del the un una y a escape room juego".split()
    )


def contains(name, text):
    terms = words(name)
    return bool(terms) and (
        terms <= words(text)
        or (
            len(norm(name)) >= 7
            and norm(name).replace(" ", "") in norm(text).replace(" ", "")
        )
    )


def select(r, page):
    name = r["nombre"]
    city = norm(r["ciudad"])
    host = urlsplit(page.url).hostname
    headline = " ".join(page.head)
    body = norm(" ".join(page.text))
    title = contains(name, headline)
    location = bool(city and " " + city + " " in " " + body + " ")
    if city == "a coruna" and host == "www.mysterygate.es":
        location = "coruna" in norm(headline)
    special = (
        host == "maytokingdom.es"
        and r["id"] == "el-secreto-de-los-magos"
        and "01013 vitoria gasteiz" in body
        and title
    )

    if not title and host == "therombocode.es" and r["id"] == "la-fuga-de-casanova":
        title = "la fuga de casanova en bilbao" in norm(headline)
    if not urlsplit(page.url).path.strip("/"):
        return 0, "", "", "inicio genérico, exige revisión manual"
    if page.flags:
        return 0, "", "", "restricción del sitio"
    best = (0, "", "", "sin señal de portada")
    for kind, alt, url in page.art:
        file = unquote(url).split("/")[-1].lower()
        if not re.search(r"\.(png|webp|jpe?g)($|[&?])", file):
            continue
        if re.fullmatch(r"[a-z]{1,3}\.(png|webp|jpe?g)", file):
            continue
        label = norm(alt + " " + file)
        if re.search(
            r"\b(logo|wordmark|favicon|header|icon|footer|cropped|voucher|regalo|solucion|puzzle|candado|pista|spoiler|equipo|grupo|interior|galeria|facebook|instagram|video|anuncio|gift|share|bandera|sponsor|bonus|slide|slider|fotos|reserva|precios|competicion|thumbnail|storefront|cup[oó]n)\b",
            label,
        ):
            continue
        if ("junior" in label) != ("junior" in norm(name)):
            continue
        by_alt, by_file = contains(name, alt), contains(name, file)
        poster = bool(
            re.search(
                r"\b(flyer|poster|cartel|portada|master vertical|caratula)\b", label
            )
        )
        if (
            host == "therombocode.es"
            and r["id"] == "la-fuga-de-casanova"
            and "casanova" in file
        ):
            by_file = True
        if not (by_alt or by_file):
            continue
        if not (title and location):
            score = 42
        elif kind == "meta":
            score = 50
        elif kind != "img":
            score = 61
        else:
            score = 70 + 10 * by_alt + 10 * by_file + 15 * poster
            if (
                host
                in (
                    "www.escapeplay.es",
                    "www.mysterygate.es",
                    "escapecollegemadrid.com",
                )
                and by_file
            ):
                score += 10
        reason = ", ".join(
            t
            for ok, t in [
                (True, kind),
                (title, "título"),
                (not title, "título incierto"),
                (location, "municipio"),
                (special, "municipio solo en pie del operador"),
                (not location, "falta municipio"),
                (poster, "cartel"),
                (by_alt, "alt"),
                (by_file, "archivo"),
                (kind == "meta", "OG insuficiente"),
            ]
            if ok
        )
        if score > best[0]:
            best = (
                min(score, 100),
                url,
                "cartel" if poster else "imagen de juego",
                reason,
            )
    return best


def evaluate(data):
    import io

    from PIL import Image

    with Image.open(io.BytesIO(data)) as im:
        w, h = im.size
        if (
            w * h > 25000000
            or im.format not in ("JPEG", "PNG", "WEBP")
            or getattr(im, "is_animated", False)
        ):
            raise ValueError("formato o tamaño")
        im.load()
        if 34853 in im.getexif():
            raise ValueError("GPS")
    return f"{w}x{h}", min(w, h) >= 280 and max(w, h) >= 400


def write(out, name, rows):
    (out / (name + ".json")).write_text(
        json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
    if not rows:
        (out / (name + ".csv")).write_text("")
    if rows:
        with (out / (name + ".csv")).open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]), delimiter=";")
            writer.writeheader()
            for r in rows:
                writer.writerow(
                    {
                        k: "'" + v
                        if isinstance(v, str) and v.startswith(("=", "+", "-", "@"))
                        else v
                        for k, v in r.items()
                    }
                )


def audit(out, cache, sample, online=False, images=False):
    start = time.monotonic()
    rooms, known = read_input()
    same_name = Counter(norm(r["nombre"]) for r in rooms)
    pages = Counter(source(r, known) for r in rooms)
    grouped, sites, rows, inventory = defaultdict(list), {}, [], []
    if (
        len(set(sample)) != len(sample)
        or len(sample) > 100
        or not set(sample) <= {x["id"] for x in rooms}
    ):
        raise ValueError("Se requieren IDs visibles únicos (máximo 100)")
    for r in rooms:
        i = r["id"]
        page = source(r, known)
        host = urlsplit(page).hostname or ""
        op = r["empresa"]
        state = "existente" if r["imagen"] else "control" if i in known else "pendiente"
        item = dict(
            id=i,
            nombre=r["nombre"],
            operador=op,
            ciudad=r["ciudad"],
            dominio=host,
            pagina=page if safe(page, host) else "",
            homonimos=same_name[norm(r["nombre"])],
            estado=state,
        )
        if state == "pendiente":
            inventory.append(item.copy())
        if i not in sample:
            continue
        item.update(
            candidata="",
            tipo="",
            confianza=0,
            motivo="",
            dimensiones="",
            bytes=0,
            sha256="",
            pagina_sha256="",
            control_url="",
            acierto="",
            origen="catálogo",
            permiso="Solo originales oficiales según titular de The Vault. Revisión antes de publicar.",
        )
        rows.append(item)
        if state == "existente":
            item["motivo"] = "imagen de catálogo prioritaria"
        elif host not in HOSTS.get(op, []) or not item["pagina"]:
            item.update(estado="excluida", motivo="dominio no verificado")
        else:
            grouped[host].append((r, item))
    write(
        out,
        "pendientes",
        sorted(inventory, key=lambda x: (x["dominio"], x["operador"], x["id"])),
    )

    def scan(host):
        site = sites[host] = Site(host, cache, online)
        for r, item in grouped[host]:
            u = item["pagina"]
            try:
                err = cache / (sha(u.encode()) + ".err")
                if err.exists() and (
                    not online or time.time() - err.stat().st_mtime < 86400
                ):
                    raise ValueError(err.read_text())
                data = site.read(u)
                item["pagina_sha256"] = sha(data)
                p = Page(u, data)
                score, url, kind, why = select(r, p)
                if pages[u] > 1:
                    url = kind = ""
                    score = min(40, score)
                    why += ", página compartida"
                if item["estado"] == "control":
                    item.update(
                        control_url=known[r["id"]]["archivo_oficial"],
                        acierto=url == known[r["id"]]["archivo_oficial"],
                        origen="manifiesto vigente",
                    )
                    match = any(
                        x[2] == known[r["id"]]["archivo_oficial"] for x in p.art
                    )
                    item.update(
                        candidata=url,
                        tipo=kind,
                        confianza=score,
                        motivo=why,
                        estado="control recuperado"
                        if match
                        else "control no recuperado",
                    )
                    continue
                item.update(
                    candidata=url,
                    tipo=kind,
                    confianza=score,
                    motivo=why,
                    estado="revisar" if url else "sin señal",
                )
            except Exception as exc:
                if online and not err.exists() and isinstance(exc, ValueError):
                    err.write_text(str(exc)[:100], encoding="utf8")
                item.update(estado="error", motivo=str(exc)[:100])

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(scan, grouped))
    counts = Counter(x["candidata"] for x in rows if x["candidata"])
    previous = {v[k] for v in known.values() for k in ("sha256", "sha256_variante")}
    for r in rooms:
        if r.get("imagen"):
            p = (ROOT / r["imagen"]).resolve()
            if (ROOT / "images") in p.parents and p.is_file():
                previous.add(sha(p.read_bytes()))

    def check(host):
        site = sites[host]
        for r, item in grouped[host]:
            url = item["candidata"]
            if not url or r["id"] in known:
                continue
            if counts[url] > 1 or url in {v["archivo_oficial"] for v in known.values()}:
                item.update(
                    estado="duplicada", motivo=item["motivo"] + ", URL repetida"
                )
                continue
            if item["confianza"] < 80 or not images or not item["ciudad"]:
                continue
            try:
                data = site.read(url, "image")
                dims, ok = evaluate(data)
                item.update(sha256=sha(data), bytes=len(data), dimensiones=dims)
                if not ok:
                    item.update(estado="baja resolución")
                elif item["confianza"] >= 90 and item["ciudad"]:
                    item.update(estado="alta")
            except Exception as exc:
                item.update(
                    estado="error", motivo=item["motivo"] + ", " + str(exc)[:80]
                )

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(check, grouped))
    dedup = Counter(x["sha256"] for x in rows if x["sha256"])
    for x in rows:
        if x["sha256"] in previous or dedup[x["sha256"]] > 1:
            x.update(estado="duplicada", motivo=x["motivo"] + ", hash repetido")
    write(out, "auditoria", rows)
    groups = Counter((x["dominio"], x["operador"]) for x in inventory)
    write(
        out,
        "grupos",
        [
            dict(dominio=h, operador=o, pendientes=n, permitido=h in HOSTS.get(o, []))
            for (h, o), n in groups.most_common()
        ],
    )
    review = [x for x in rows if x["estado"] in ("alta", "revisar") and x["sha256"]]
    write(out, "revision", review)
    stats = dict(
        revision=len(review),
        visibles=len(rooms),
        pendientes=len(inventory),
        muestra=len(rows),
        estados=dict(Counter(x["estado"] for x in rows)),
        dominios=len(sites),
        consultas=sum(s.requests for s in sites.values()),
        cache=sum(s.hits for s in sites.values()),
        segundos=round(time.monotonic() - start, 2),
    )
    (out / "resumen.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2))
    print(stats)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--cache", type=Path, required=True)
    group = cli.add_mutually_exclusive_group()
    group.add_argument(
        "--sample", type=Path, help="JSON array of visible IDs, maximum 100"
    )
    group.add_argument("--operator", help="Exact operator name, pending rooms only")
    cli.add_argument("--online", action="store_true")
    cli.add_argument("--images", action="store_true")
    args = cli.parse_args()
    for folder in (args.out, args.cache):
        if folder.resolve() == ROOT or ROOT in folder.resolve().parents:
            cli.error("Usa directorios externos al repositorio")
        folder.mkdir(parents=True, exist_ok=True)
    sample = []
    if args.images:
        try:
            import PIL.Image  # noqa: F401
        except ImportError:
            cli.error("La inspección opcional de imágenes requiere Pillow")
    if args.sample:
        sample = json.loads(args.sample.read_text(encoding="utf8"))
        if not isinstance(sample, list) or not all(isinstance(i, str) for i in sample):
            cli.error("Se requiere una lista de IDs")
    elif args.operator:
        rooms, known = read_input()
        sample = [
            r["id"]
            for r in rooms
            if r["empresa"] == args.operator
            and not r["imagen"]
            and r["id"] not in known
        ]
        if not sample:
            cli.error("Operador sin pendientes o nombre incorrecto")
    if args.online and not sample:
        cli.error("Indica --operator o --sample antes de solicitar acceso a red")
    audit(args.out, args.cache, sample, args.online, args.images)

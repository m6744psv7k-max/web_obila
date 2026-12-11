#!/usr/bin/env python3
"""Actualiza data.json con la clasificación/resultados de la FEB y noticias del club."""
import json, re, sys, urllib.request, urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin
from bs4 import BeautifulSoup
from zoneinfo import ZoneInfo

FEB_URL = 'https://www.feb.es/competiciones/resultados/tercerafeb/3/2026'
FEB_URLS = [FEB_URL, 'https://baloncestoenvivo.feb.es/resultados/ligaeba/3/2026']
US = 'HOTEL 4POSTES - ÁVILA AUTÉNTICA - EL BULEVAR'
UA = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'es-ES,es;q=0.9,en;q=0.5',
    'Referer': 'https://www.feb.es/',
}

def get(url, tries=4):
    """Descarga con reintentos (la FEB devuelve a veces 503 'Backend fetch failed')."""
    import time
    err = None
    for i in range(tries):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40).read().decode('utf-8', 'replace')
        except Exception as e:
            err = e
            print(f'  intento {i + 1}/{tries} fallido en {url}: {e}')
            if i < tries - 1: time.sleep(8 * (i + 1))
    raise err

def txt(c): return c.get_text(' ', strip=True)

def parse_feb(html):
    soup = BeautifulSoup(html, 'html.parser')
    page = soup.get_text(' ', strip=True)
    t, played, nxt = [], [], []
    for tb in soup.find_all('table'):
        rows = tb.find_all('tr')
        if not rows: continue
        head = [txt(c) for c in rows[0].find_all(['th', 'td'])]
        if 'PJ' in head and 'Equipo' in head:
            for r in rows[1:]:
                c = [txt(x) for x in r.find_all('td')]
                if len(c) >= 7 and c[0].isdigit():
                    t.append([int(c[0]), c[1], int(c[2]), int(c[3]), int(c[4]), int(c[5]), int(c[6])])
        elif 'Equipos' in head and 'Resultado' in head:
            for r in rows[1:]:
                tds = r.find_all('td')
                if len(tds) < 4: continue
                names = [txt(a) for a in tds[0].find_all('a')]
                if len(names) != 2:
                    print('  fila ignorada (equipos no reconocidos):', txt(tds[0])[:80]); continue
                res, fecha, hora = txt(tds[1]), txt(tds[2]), txt(tds[3])
                la = tds[1].find('a')
                link = urljoin(FEB_URL, la['href']) if la is not None and la.get('href') else ''
                dm = re.match(r'(\d\d)/(\d\d)', fecha)
                if not dm: continue
                dd = f'{dm.group(1)}/{dm.group(2)}'
                if re.match(r'^\d+\s*-\s*\d+$', res):
                    played.append([names[0], names[1], res.replace(' ', ''), dd, link])
                else:
                    nxt.append([names[0], names[1], f'{dd} · {hora}', link])
    m = re.search(r'Pr[oó]xima Jornada\s+(\d+)', page)
    if m: rnd = int(m.group(1))
    else:
        ms = re.findall(r'Resultados Jornada\s+(\d+)', page)
        rnd = max(map(int, ms)) + 1 if ms else None
    ms = re.findall(r'Resultados Jornada\s+(\d+)', page)
    r1 = max(map(int, ms)) if ms else (rnd - 1 if rnd else None)
    # Mínimo imprescindible: clasificación con el Óbila y algún resultado.
    # Si no hay próximos partidos (semana de descanso/parón) se publica la lista vacía y la web muestra "fecha por confirmar".
    if len(t) < 10 or not played or not any(r[1] == US for r in t):
        raise ValueError(f'FEB: datos incompletos (equipos={len(t)}, jugados={len(played)}, próximos={len(nxt)}, jornada={rnd})')
    out = {'us': US, 't': t, 'j1': played, 'j2': nxt, 'round': rnd or (r1 + 1 if r1 else 3)}
    if r1: out['r1'] = r1
    return out

CAL_URL = 'https://www.feb.es/competiciones/calendario/tercerafeb/3/2026'

def clasificar(partidos):
    """Clasificación a partir de los resultados [(local, visitante, pl, pv)].
    Orden: puntos (2 victoria, 1 derrota); desempate por diferencia general y puntos a favor
    (comprobado contra la clasificación oficial de la FEB de la jornada 8)."""
    st = {}
    for a, b, pa, pb in partidos:
        for n in (a, b): st.setdefault(n, [0, 0, 0, 0, 0])      # PJ PG PP PF PC
        A, B = st[a], st[b]
        A[0] += 1; B[0] += 1; A[3] += pa; A[4] += pb; B[3] += pb; B[4] += pa
        if pa > pb: A[1] += 1; B[2] += 1
        else: B[1] += 1; A[2] += 1
    pts = lambda n: 2 * st[n][1] + st[n][2]
    orden = []
    for v in sorted({pts(n) for n in st}, reverse=True):
        g = [n for n in st if pts(n) == v]
        orden += sorted(g, key=lambda n: (-(st[n][3] - st[n][4]), -st[n][3]))
    return [[i + 1, n, *st[n][:3], st[n][3], st[n][4]] for i, n in enumerate(orden)]

def parse_calendar(html):
    """Plan B: la página de calendario de la FEB (todas las jornadas) → mismo formato que parse_feb."""
    soup = BeautifulSoup(html, 'html.parser')
    jornadas = []
    for h in soup.find_all('h1', class_='titulo-modulo'):
        m = re.match(r'Jornada\s+(\d+)\s+(\d\d/\d\d)/\d{4}', txt(h))
        tb = h.find_next('table')
        if not m or tb is None: continue
        filas = []
        for r in tb.find_all('tr'):
            loc, fec, vis = r.find('td', class_='local'), r.find('td', class_=['fecha','resultado']), r.find('td', class_='visitante')
            if not (loc and fec and vis): continue
            a, b, f = loc.find('a'), vis.find('a'), fec.find('a')
            if not (a and b and f): continue
            filas.append((txt(a), txt(b), f.get_text('|', strip=True), urljoin(CAL_URL, f.get('href', ''))))
        jornadas.append((int(m.group(1)), m.group(2), filas))
    jugados, t_part, nxt, played_j = [], [], [], []
    ult = None
    for n, fecha, filas in jornadas:
        for a, b, res, link in filas:
            rm = re.match(r'^(\d+)\s*-\s*(\d+)$', res)
            if rm:
                t_part.append((a, b, int(rm.group(1)), int(rm.group(2))))
                jugados.append((n, a, b, res.replace(' ', ''), fecha, link))
    if not jugados: raise ValueError('calendario: sin resultados')
    ult = max(j[0] for j in jugados)
    played_j = [[a, b, r, f, l] for n, a, b, r, f, l in jugados if n == ult]
    sig = ult + 1
    for n, fecha, filas in jornadas:
        if n != sig: continue
        for a, b, res, link in filas:
            if re.match(r'^\d+\s*-\s*\d+$', res): continue
            parts = res.split('|')
            d = re.search(r'(\d\d)/(\d\d)/\d{4}', ' '.join(parts)); hh = re.search(r'\d\d:\d\d', ' '.join(parts))
            nxt.append([a, b, f'{d.group(1)}/{d.group(2)} · {hh.group(0)}' if d and hh else fecha + ' · por confirmar', ''])
    t = clasificar(t_part)
    if len(t) < 10 or not any(r[1] == US for r in t):
        raise ValueError('calendario: clasificación incompleta')
    return {'us': US, 't': t, 'j1': played_j, 'j2': nxt, 'round': sig, 'r1': ult}

OBILA_RE = re.compile(r'[óo]bila|4\s?postes', re.I)
BASKET_RE = re.compile(r'baloncesto|basket|tercera\s+feb|\bfeb\b|canasta|triple', re.I)
OTRO_DEPORTE_RE = re.compile(r'f[úu]tbol|rfef|balompi|\bgoles?\b|laliga|la\s+liga|portero|penalti|balonmano|voleibol|rugby', re.I)

def es_noticia_del_club(title):
    """Solo noticias del Óbila o de baloncesto; descarta otros deportes (p. ej. ligas de fútbol)."""
    if OBILA_RE.search(title): return not (OTRO_DEPORTE_RE.search(title) and not BASKET_RE.search(title))
    return bool(BASKET_RE.search(title)) and not OTRO_DEPORTE_RE.search(title)

def parse_news(xml_text, old, strict=True):
    root = ET.fromstring(xml_text)
    out, limit = [], datetime.now(timezone.utc) - timedelta(days=150)
    for it in root.iter('item'):
        title = (it.findtext('title') or '').strip()
        link = (it.findtext('link') or '').strip()
        src_el = it.find('source')
        src = (src_el.text or '').strip() if src_el is not None else ''
        if src and title.endswith(' - ' + src): title = title[:-(len(src) + 3)]
        if strict and not OBILA_RE.search(title): continue
        if not es_noticia_del_club(title): continue
        try: dt = parsedate_to_datetime(it.findtext('pubDate'))
        except Exception: continue
        if dt < limit: continue
        out.append({'date': dt.strftime('%Y-%m-%d'), 'src': src, 'url': link, 'title': title, 'body': ''})
    seen = {n['url'] for n in out}
    out += [n for n in old if n['url'] not in seen and es_noticia_del_club(n['title'])]
    out.sort(key=lambda n: n['date'], reverse=True)
    return out[:30]

def hay_partido_ahora(data):
    """True si algún partido de la jornada actual está empezando o en juego (de -15 min a +2,5 h)."""
    ahora = datetime.now(ZoneInfo('Europe/Madrid')).replace(tzinfo=None)
    for m in data.get('FEB', {}).get('j2', []):
        x = re.search(r'(\d\d)/(\d\d)\s·\s(\d\d):(\d\d)', str(m[2]))
        if not x: continue
        d, mo, h, mi = map(int, x.groups())
        ini = datetime(2026 if mo >= 7 else 2027, mo, d, h, mi)
        if ini - timedelta(minutes=15) <= ahora <= ini + timedelta(minutes=150): return True
    return False

def main_live():
    """Modo directo: solo clasificación/resultados, y solo escribe si hay cambios."""
    data = json.load(open('data.json', encoding='utf-8'))
    if not hay_partido_ahora(data):
        print('NO_LIVE: sin partidos en juego'); return
    try:
        nuevo = parse_feb(get(FEB_URL, tries=2))
    except Exception as e:
        print('AVISO FEB:', e); return
    if nuevo == data.get('FEB'):
        print('Sin cambios'); return
    data['FEB'] = nuevo
    ahora = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    data['feb_updated'] = ahora; data['updated'] = ahora
    json.dump(data, open('data.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('FEB actualizado en directo')

def main():
    if '--live' in sys.argv: return main_live()
    data = json.load(open('data.json', encoding='utf-8'))
    failed = False
    try:
        last = None
        for u in FEB_URLS + [CAL_URL]:
            try:
                data['FEB'] = (parse_calendar if u == CAL_URL else parse_feb)(get(u)); last = None
                print('FEB OK (' + u + '): jornada', data['FEB']['round'], '· próximos:', len(data['FEB']['j2'])); break
            except Exception as e:
                last = e; print('AVISO FEB en', u, '->', e)
        if last: raise last
        data['feb_updated'] = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    except Exception as e:
        failed = True; print('AVISO FEB:', e)
    try:
        q = '("Óbila" OR "Hotel 4Postes") baloncesto'
        url = 'https://news.google.com/rss/search?q=' + urllib.parse.quote(q) + '&hl=es&gl=ES&ceid=ES:es'
        auto = parse_news(get(url), data.get('news_auto', []))
        # Diario de Ávila (sección «Óbila Club de Basket»): todo lo que publique sobre el club
        try:
            q2 = 'site:diariodeavila.es ("Óbila" OR "4Postes" OR "Tercera FEB")'
            url2 = 'https://news.google.com/rss/search?q=' + urllib.parse.quote(q2) + '&hl=es&gl=ES&ceid=ES:es'
            auto = parse_news(get(url2), auto, strict=False)
        except Exception as e:
            print('AVISO Diario de Ávila:', e)
        # no repetir lo que ya está resumido a mano (mismo medio y día)
        manual = {(n['src'], n['date']) for n in data.get('news_manual', [])}
        data['news_auto'] = [n for n in auto if (n['src'], n['date']) not in manual]
        print('Noticias OK:', len(data['news_auto']))
    except Exception as e:
        print('AVISO noticias:', e)
    data['updated'] = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    json.dump(data, open('data.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    sys.exit(1 if failed else 0)

if __name__ == '__main__':
    main()

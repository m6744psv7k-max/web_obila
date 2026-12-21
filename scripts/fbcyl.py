#!/usr/bin/env python3
"""Actualiza en data.json los resultados y calendarios de la cantera (FBCyL).

Cada competición tiene un PDF con dirección fija:
    https://www.fbcyl.es/competiciones/resultados/pdf/<ID>/
El script lo descarga, lee los partidos (jornada, equipos, marcador, fecha y hora)
y los vuelve a escribir en data.json -> STAT[equipo]. Nunca borra partidos ni marcadores:
solo corrige fechas/horas y añade marcadores nuevos. La clasificación la calcula la web.

Uso:
    python scripts/fbcyl.py                 # descarga y actualiza data.json
    python scripts/fbcyl.py --dry-run       # solo muestra los cambios
    python scripts/fbcyl.py --text 7422=ruta.txt   # prueba con un texto ya extraído
"""
import json, re, subprocess, sys, tempfile, unicodedata, urllib.request
from datetime import datetime, timezone

PDF_URL = 'https://www.fbcyl.es/competiciones/resultados/pdf/%s/'
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36', 'Accept': 'application/pdf,*/*', 'Accept-Language': 'es-ES,es;q=0.9'}

# id de equipo de la web -> (id de competición FBCyL, es_copa)
# Para añadir un equipo: abrir su grupo en fbcyl.es, copiar el número del final de la dirección.
COMPETICIONES = {
    'senior-f':   [('7466', False)],
    'senior-m-1': [('7615', True)],      # Copa. Falta el id de la liga (Lebronto-Muñochas).
    'senior-m-2': [('7422', False)],
    'jun-m-aut':  [('7427', False)],
    'cad-m-aut':  [('7430', False)],
    'inf-m-aut':  [('7433', False)],
    'inf-f-aut':  [('7441', False)],
    'inf-m-prov': [('7409', False)],
    'jc-m-prov':  [('7414', False)],
    'jc-f-prov':  [('7467', False)],
    'mini-v':     [('7501', False)],
    'mini-b':     [('7501', False)],
    # 'mini-a':   [('?????', False)],    # Falta el id del grupo del Mini Mixto Azul.
}

def norm(s):
    s = unicodedata.normalize('NFD', str(s).casefold())
    s = ''.join(c for c in s if unicodedata.category(c) != 'Mn')
    return re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9]+', ' ', s)).strip()

def pdf_texto(url):
    data = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read()
    with tempfile.NamedTemporaryFile(suffix='.pdf') as f:
        f.write(data); f.flush()
        try:
            return subprocess.run(['pdftotext', '-layout', f.name, '-'], capture_output=True, text=True, check=True).stdout
        except Exception:
            from pypdf import PdfReader
            return '\n'.join((p.extract_text() or '') for p in PdfReader(f.name).pages)

FECHA = re.compile(r'(\d{2})-(\d{2})-(\d{4})\s+(\d{2}:\d{2})')
SCORE = re.compile(r'(\d+)\s*-\s*(\d+)\s*$')
CABECERA = re.compile(r'Jornada\s+(\d+)', re.I)

def lineas_partido(texto):
    """Devuelve [(jornada, 'EQUIPO A - EQUIPO B', marcador|None, 'aaaa-mm-dd', 'hh:mm')]"""
    out, j, en_clasif = [], None, False
    # Los nombres largos se parten en dos líneas del PDF: se unen las líneas de partido sin fecha con las siguientes.
    lins, buf = [], ''
    for raw in texto.splitlines():
        l = raw.replace('|', '  ').strip()
        if not l: continue
        if buf:
            buf += ' ' + l
            if FECHA.search(l) or len(buf) > 400: lins.append(buf); buf = ''
            continue
        if re.match(r'^\(?\d{5,7}\)?:?\s', l) and not FECHA.search(l): buf = l; continue
        lins.append(l)
    if buf: lins.append(buf)
    for l in lins:
        m = CABECERA.fullmatch(l.strip()) or (CABECERA.match(l) if len(l) < 14 else None)
        if m: j, en_clasif = int(m.group(1)), False; continue
        if l.lower().startswith('clasificaci'): en_clasif = True; continue
        if en_clasif or j is None: continue
        f = FECHA.search(l)
        if not f: continue
        antes = l[:f.start()].strip()
        antes = re.sub(r'^\(?\d+\)?:?\s*', '', antes)          # id del partido
        sc = SCORE.search(antes)
        marcador = None
        if sc and re.search(r'\s', antes[:sc.start()] + ' '):   # hay algo antes del marcador
            marcador = (int(sc.group(1)), int(sc.group(2))); antes = antes[:sc.start()].strip()
        antes = re.sub(r'\s+-\s*$', '', antes).strip()
        antes = re.sub(r'\s{2,}', ' ', antes)
        hora = '' if f.group(4) == '00:00' else f.group(4)
        out.append((j, antes, marcador, '%s-%s-%s' % (f.group(3), f.group(2), f.group(1)), hora))
    return out

class Equipos:
    def __init__(self, stat):
        self.nombres = {}
        for x in stat['matches']:
            for n in (x['h'], x['a']): self.nombres[norm(n)] = n
        self.ob = [n for n in self.nombres.values() if 'obila' in norm(n)]
    def resolver(self, lado):
        n = norm(lado)
        if not n: return None
        if 'obila' in n:
            if len(self.ob) == 1: return self.ob[0]
            for o in self.ob:
                if norm(o).split()[-1] in n.split(): return o
            return None
        if n in self.nombres: return self.nombres[n]
        junto = {k.replace(' ', ''): v for k, v in self.nombres.items()}   # 'CBPALENCIA' = 'CB Palencia'
        if n.replace(' ', '') in junto: return junto[n.replace(' ', '')]
        c = [v for k, v in self.nombres.items() if len(n) >= 8 and (k.startswith(n) or n.startswith(k))]
        return c[0] if len(c) == 1 else None
    def separar(self, texto):
        partes = texto.split(' - ')
        for i in range(1, len(partes)):
            a, b = self.resolver(' - '.join(partes[:i])), self.resolver(' - '.join(partes[i:]))
            if a and b and a != b: return a, b
        return None

def aplicar(stat, partidos, copa):
    eq, cambios, sin_resolver = Equipos(stat), [], 0
    for j, texto, marcador, fecha, hora in partidos:
        par = eq.separar(texto)
        if not par: sin_resolver += 1; print('  ? no reconozco:', texto); continue
        h, a = par
        ex = next((x for x in stat['matches'] if x['h'] == h and x['a'] == a and bool(x.get('c')) == copa), None)
        if ex is None:
            n = {'j': j, 'd': fecha, 't': hora, 'h': h, 'a': a, 'hs': marcador[0] if marcador else '', 'as': marcador[1] if marcador else ''}
            if copa: n['c'] = 'Copa'
            stat['matches'].append(n); cambios.append('NUEVO  J%d %s - %s %s' % (j, h, a, fecha)); continue
        antes = (ex['d'], ex['t'], ex['hs'], ex['as'])
        ex['j'] = j; ex['d'] = fecha
        if hora: ex['t'] = hora
        if marcador: ex['hs'], ex['as'] = marcador          # nunca se borra un marcador ya guardado
        if (ex['d'], ex['t'], ex['hs'], ex['as']) != antes:
            cambios.append('J%d %s - %s: %s %s %s-%s -> %s %s %s-%s' % ((j, h, a) + antes[:2] + (antes[2], antes[3]) + (ex['d'], ex['t'], ex['hs'], ex['as'])))
    stat['matches'].sort(key=lambda x: (bool(x.get('c')), x['j'], x['d'], x['t']))
    return cambios, sin_resolver

def main():
    dry = '--dry-run' in sys.argv
    textos = dict(a.split('=', 1) for a in sys.argv[1:] if '=' in a and not a.startswith('--'))
    if '--text' in sys.argv:
        textos = dict(a.split('=', 1) for a in sys.argv if re.fullmatch(r'\d+=.+', a))
    data = json.load(open('data.json', encoding='utf-8'))
    total, fallos, cache = 0, 0, {}
    for equipo, comps in COMPETICIONES.items():
        if equipo not in data['STAT']: continue
        for cid, copa in comps:
            try:
                if cid not in cache:
                    cache[cid] = open(textos[cid], encoding='utf-8').read() if cid in textos else pdf_texto(PDF_URL % cid)
                partidos = lineas_partido(cache[cid])
                if not partidos: raise ValueError('el PDF no tiene partidos reconocibles')
                cambios, sr = aplicar(data['STAT'][equipo], partidos, copa)
                print('%s (FBCyL %s): %d partidos leídos, %d cambios%s' % (equipo, cid, len(partidos), len(cambios), ', %d sin reconocer' % sr if sr else ''))
                for c in cambios: print('   ', c)
                total += len(cambios)
                if sr > len(partidos) // 3: fallos += 1
            except Exception as e:
                fallos += 1; print('AVISO %s (FBCyL %s): %s' % (equipo, cid, e))
    if total and not dry:
        ahora = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        data['cantera_updated'] = ahora; data['updated'] = ahora
        json.dump(data, open('data.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('TOTAL cambios:', total, '| grupos con problemas:', fallos)
    sys.exit(1 if fallos else 0)

if __name__ == '__main__':
    main()

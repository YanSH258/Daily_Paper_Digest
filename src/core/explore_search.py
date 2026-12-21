"""Bounded, read-only scholarly searches. No database writes or LLM calls."""
import math
import os
import re
import time
import unicodedata
from collections import Counter
from contextlib import nullcontext
from urllib.parse import quote, unquote

import requests

from core.rate_limiter import get_domain_limiter
from integrations import openalex, crossref

_URL = dict(openalex=openalex.OPENALEX_URL, crossref='https://api.crossref.org/works',
            s2='https://api.semanticscholar.org/graph/v1/paper')
_OA = ('id,doi,title,publication_year,abstract_inverted_index,referenced_works,is_retracted,'
       'authorships,primary_location,cited_by_count,open_access,type')
_S2 = 'externalIds,title,venue,year,authors,abstract,citationCount,isOpenAccess,publicationTypes,url'
_DOI = re.compile(r'\b10\.\d{4,9}/[^\s<>"?#]+', re.I)
_STOP = set('a an and the in of for with by to at on or from is are as using via through this that we our its these it be was were has have can into their which'.split())


def _dois(text):
    return {s.lower().rstrip('.,;:。') for s in _DOI.findall(unquote(text))}


def pdf_doi(data: bytes) -> str:
    if not data.startswith(b'%PDF-') or len(data) > 20 * 1024 * 1024:
        raise ValueError('请选择 20 MB 以内的 PDF 文件')
    try:
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz
        with fitz.open(stream=data, filetype='pdf') as doc:
            found = _dois(doc[0].get_text())
    except Exception:
        raise ValueError('无法读取 PDF 首页，请直接输入 DOI') from None
    if len(found) != 1:
        raise ValueError('首页未识别出唯一 DOI，请核对后手动输入')
    return found.pop()


def _norm(text):
    return ' '.join(re.findall(r'[^\W_]+', unicodedata.normalize('NFKC', text or '').casefold()))


def _tokens(text):
    return [w[:-1] if len(w) > 4 and w.endswith('s') and not w.endswith(('ss', 'is', 'us')) else w
            for w in _norm(text).split() if w not in _STOP]


def _paper(src, w):
    if src == 'openalex':
        a = openalex._normalize_work(w)
        a.update(authors=', '.join(a['authors']), year=w.get('publication_year'),
                 citations=w.get('cited_by_count'), oa=(w.get('open_access') or {}).get('is_oa'),
                 type=w.get('type'), _id=w.get('id'), _refs=w.get('referenced_works') or [],
                 _related=w.get('related_works') or [])
    elif src == 'crossref':
        a = crossref._normalize_item(w)
        date = (w.get('issued') or w.get('published') or {}).get('date-parts') or [[]]
        a.update(year=(date[0] or [0])[0], citations=w.get('is-referenced-by-count'),
                 type='article' if w.get('type') == 'journal-article' else w.get('type'))
    else:
        types = w.get('publicationTypes') or []
        a = dict(doi=(w.get('externalIds') or {}).get('DOI'), title=w.get('title'), year=w.get('year'),
                 authors=', '.join(x.get('name') or '' for x in w.get('authors') or []),
                 journal=w.get('venue') or '', citations=w.get('citationCount'), url=w.get('url'),
                 abstract=w.get('abstract'), oa=w.get('isOpenAccess'),
                 type='review' if 'Review' in types else 'article' if 'JournalArticle' in types else '')
    a.update(doi=(a.get('doi') or '').lower(), title=(a.get('title') or '').strip(),
             year=int(a.get('year') or 0), abstract=a.get('abstract') or '', type=a.get('type') or '',
             citations=int(a.get('citations') or 0), oa=bool(a.get('oa')), sources=[src],
             shared_refs=0, cites_seed=False, in_seed_refs=False, reason='', score=0)
    if a['doi']:
        a['url'] = 'https://doi.org/' + a['doi']
    elif not re.match(r'^https?://', a.get('url') or '', re.I):
        a['url'] = ''
    if a['abstract']:
        a.update(abstract_source={'openalex':'OpenAlex','crossref':'Crossref','s2':'Semantic Scholar'}.get(src,src),
                 abstract_url=a['url'])
    return a


def _get(source, path, params, api_key):
    url = _URL[source] + path
    headers = {'User-Agent': 'Daily-Paper-Digest/1.0'}
    if source == 'openalex':
        key = api_key or os.environ.get('OPENALEX_API_KEY') or openalex._API_KEY
        if key:
            params = dict(params, api_key=key)
    if source == 's2' and os.getenv('S2_API_KEY'):
        headers['x-api-key'] = os.environ['S2_API_KEY']
    for attempt in range(2):
        with openalex._openalex_lock if source == 'openalex' else nullcontext():
            if source == 'openalex' and openalex.is_cooling_down():
                raise ValueError('HTTP 429')
            if not get_domain_limiter().acquire(url, timeout=8):
                raise ValueError('本地请求限流')
            try:
                with requests.get(url, params=params, headers=headers, timeout=(5, 16)) as r:
                    if r.status_code == 429:
                        wait = openalex._retry_after(r.headers.get('Retry-After')) or 2
                        if source == 'openalex':
                            openalex._set_cooldown(wait)
                        if not attempt and wait <= 4:
                            time.sleep(wait)
                            continue
                    if not r.ok:
                        raise ValueError('HTTP %d' % r.status_code)
                    return r.json()
            except requests.RequestException:
                raise ValueError('连接失败或响应无效') from None


def _rank(rows, seed, text):
    """similar-papers weighting, with monotonic display scaling to 0–10."""
    vectors = [Counter(_tokens(p['title'])*4 + _tokens(p['abstract'])) for p in [seed or dict(title=text, abstract='')]+rows]
    df = Counter(t for v in vectors for t in v)

    def unit(v):
        z = {k: math.log1p(n)*(1+math.log((len(vectors)+1)/(df[k]+1))) for k, n in v.items()}
        length = math.hypot(*z.values()) or 1
        return {k: x/length for k, x in z.items()}

    target = unit(vectors[0])
    terms = set(_tokens(text))
    pairs = [set(_tokens(s)) for s in re.findall(r'\b\w+/\w+\b', unicodedata.normalize('NFKC', text))]
    refs = set(seed.get('_refs', []))
    for a, vector in zip(rows, vectors[1:]):
        hits = terms.intersection(_tokens(a['title']))
        cos = sum(target.get(k, 0)*x for k, x in unit(vector).items())
        links = set(a.get('_refs', []))
        shared = len(links & refs)
        graph = shared / math.sqrt(max(1, len(links)*len(refs)))
        a.update(shared_refs=shared, cites_seed=seed.get('_id') in links, in_seed_refs=a.get('_id') in refs)
        score = (.45*cos + .4*len(hits)/max(1, len(terms)) + .12*graph +
                 .03*(a['cites_seed'] or a['in_seed_refs']) + .12*any(len(p)==2 and p <= hits for p in pairs))
        a['score'] = round(10*(1-math.exp(-3*score))/(1-math.exp(-3*1.12)), 3)
        reasons = []
        if hits:
            reasons.append('标题匹配 ' + ', '.join(sorted(hits)[:8]))
        if a['cites_seed']:
            reasons.append('引用种子论文')
        if a['in_seed_refs']:
            reasons.append('种子论文的参考文献')
        if shared:
            reasons.append(f'共同参考文献 {shared} 篇')
        a['reason'] = '；'.join(reasons) or '数据库候选，需核实主题相关性'
    rows.sort(key=lambda x: -x['score'])


def search(params: dict) -> dict:
    mode = params.get('mode', 'keyword')
    query = str(params.get('query') or '').strip()
    focus = str(params.get('focus') or '').strip()
    keywords = str(params.get('keywords') or query).strip()
    sources = params.get('sources', ['openalex', 'crossref'])
    kind = params.get('type') or ''
    start, end = (int(params.get(k) or 0) for k in ('year_from', 'year_to'))
    limit = max(1, min(200, int(params.get('limit') or 50)))
    if not isinstance(sources, list) or not sources or any(not isinstance(x, str) or x not in _URL for x in sources):
        raise ValueError('请选择有效数据库')
    if (mode not in ('keyword', 'similar', 'research') or kind not in ('', 'article', 'review')
            or not query or max(map(len, (query, focus, keywords))) > 3000
            or any(y and not 1000 <= y <= 9999 for y in (start, end)) or start and end and start > end):
        raise ValueError('请检查模式、检索词和年份范围')
    warnings, queries, pool, seed = [], [], [], {}
    successful = 0
    excluded = set()

    def fetch(src, label, path='', single=False, **args):
        nonlocal successful
        queries.append(f'{src} · {label} · {path} ' + ' '.join(f'{k}={v}' for k, v in args.items() if k not in ('select', 'fields')))
        try:
            data = _get(src, path, args, params.get('openalex_api_key') if src == 'openalex' else None)
            if src == 'crossref':
                data = data['message']
            items = [data] if single else data[dict(openalex='results', crossref='items', s2='data')[src]]
            out = []
            for item in items:
                a = _paper(src, item)
                if item.get('is_retracted'):
                    if a['doi']:
                        excluded.add(a['doi'])
                elif a['title']:
                    out.append(a)
            if label not in ('种子', '题名确认'):
                successful += 1
            return out
        except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
            error = str(exc) if isinstance(exc, ValueError) and str(exc).startswith(('HTTP ', '本地请求', '连接失败')) else '响应格式错误'
            warnings.append(f'{src} {label}：{error}')
            return []

    n = min(100, max(50, limit))
    oa_filters, cr_filters = [], []
    for year, side, md in [(start, 'from', '-01-01'), (end, 'until', '-12-31')]:
        if year:
            oa_side = 'to' if side == 'until' else side
            oa_filters.append(f'{oa_side}_publication_date:{year}{md}')
            cr_filters.append(f'{side}-pub-date:{year}{md}')
    if kind:
        oa_filters.append('type:'+kind)

    def oa(label, filt='', **kw):
        filters = ','.join(x for x in oa_filters+[filt] if x)
        if filters:
            kw['filter'] = filters
        return fetch('openalex', label, select=_OA, per_page=100, **kw)

    def lookup(src, text, resolve=False):
        label = '题名确认' if resolve else '主题检索'
        if src == 'openalex':
            if resolve:
                return fetch(src, label, search=text, select=_OA+',related_works', per_page=5)
            return oa(label, search=text)
        if src == 'crossref':
            extra = {'filter': ','.join(cr_filters)} if cr_filters and not resolve else {}
            return fetch(src, label, rows=5 if resolve else n, **{'query.title': text}, **extra)
        extra = {'year': f'{start or ""}-{end or ""}'} if (start or end) and not resolve else {}
        return fetch(src, label, '/search', query=text, fields=_S2, limit=5 if resolve else n, **extra)

    def expand():
        if not seed.get('_id'):
            warnings.append('无 OpenAlex 种子记录，仅进行文本检索')
            return
        pool.extend(oa('引用种子的论文', 'cites:'+seed['_id'].split('/')[-1]))
        for key, label in [('_refs', '参考文献'), ('_related', '关联论文')]:
            ids = [x.split('/')[-1] for x in seed[key][:100]]
            for i in range(0, len(ids), 40):
                pool.extend(oa(label, 'openalex:'+'|'.join(ids[i:i+40])))

    if mode == 'similar':
        found = _dois(query)
        if len(found) > 1:
            raise ValueError('请提供单篇论文的 DOI')
        doi = next(iter(found), '')
        for src in _URL:
            if src not in sources:
                continue
            if doi:
                prefix = dict(openalex='/doi:', crossref='/', s2='/DOI:')[src]
                args = dict(openalex={'select': _OA+',related_works'}, crossref={}, s2={'fields': _S2})[src]
                matches = [a for a in fetch(src, '种子', prefix+quote(doi, safe='/'), True, **args) if a['doi'] == doi]
            else:
                matches = [a for a in lookup(src, query, True) if _norm(a['title']) == _norm(query)]
            if len(matches) == 1:
                seed = matches[0]
                break
            if len(matches) > 1:
                raise ValueError('题名对应多篇论文，请输入 DOI')
        if not seed:
            raise ValueError('无法确认种子，请核对 DOI 或完整题名。' + ' '.join(warnings))
        keywords = focus or seed['title']
        expand()
    for src in _URL:
        if src not in sources:
            continue
        if src == 'openalex' and mode == 'similar' and not focus and 'crossref' in sources and pool:
            continue
        items = lookup(src, keywords)
        for alternative in params.get("extra_queries", []):
            items.extend(lookup(src, alternative))
        if src == 'crossref' and mode == 'similar' and 'openalex' in sources:
            ids = [a['doi'] for a in items if a['doi'] and not re.search(r'[,|]', a['doi'])]
            for i in range(0, len(ids), 40):
                pool.extend(oa('题名补全', 'doi:'+'|'.join(ids[i:i+40])))
        pool.extend(items)
    if not successful:
        raise ValueError('检索失败。' + ' '.join(warnings))
    if mode == 'research' and 'openalex' in sources:
        # Expand the strongest topical result, keeping it in the results as well.
        candidates = [a for a in pool if a.get('_id')]
        if candidates:
            _rank(candidates, {}, keywords)
            seed = candidates[0].copy()
            expand()
    rows, by_doi, by_title = [], {}, {}
    for a in pool:
        title, doi = _norm(a['title']), a['doi']
        if (not title or doi in excluded or (mode == 'similar' and
                (title == _norm(seed['title']) or doi and doi == seed['doi']))):
            continue
        old = by_doi.get(doi) or by_title.get(title)
        if old:
            for key, value in a.items():
                if not old.get(key):
                    old[key] = value
            old['sources'] = sorted(set(old['sources']+a['sources']))
            if old['doi']:
                by_doi[old['doi']] = old
            by_title[title] = old
        else:
            rows.append(a)
            by_title[title] = a
            if doi:
                by_doi[doi] = a
    rows = [a for a in rows if (not start or a['year'] >= start) and (not end or 0 < a['year'] <= end)
            and (not kind or a['type'] == kind)]
    if kind == 'review' and 'crossref' in sources:
        warnings.append('Crossref 期刊元数据未细分综述，仅保留其他来源明确标注的综述')
    _rank(rows, seed, ' '.join([keywords, *params.get('extra_queries', [])]))
    for a in rows+[seed]:
        for k in ('_id', '_refs', '_related'):
            a.pop(k, None)
    return dict(seed=seed, papers=rows if "extra_queries" in params else rows[:limit], total=len(rows), queries=queries, warnings=warnings)

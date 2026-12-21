import unittest
from unittest.mock import patch

from core.explore_search import pdf_doi, search


def work(i, title, refs=(), year=2023):
    return dict(id=f'https://openalex.org/W{i}', doi=f'https://doi.org/10.5555/a{i}', title=title,
                referenced_works=[f'https://openalex.org/W{j}' for j in refs], publication_year=year)


class SearchTests(unittest.TestCase):
    def test_date_filter_by_source(self):
        with patch('core.explore_search._get', side_effect=[
            {'results':[work(1,'MOF')]}, {'message':{'items':[]}}
        ]) as get:
            search(dict(query='MOF',year_from=2022,year_to=2026))
        self.assertEqual(get.call_args_list[0].args[2]['filter'],
                         'from_publication_date:2022-01-01,to_publication_date:2026-12-31')
        self.assertEqual(get.call_args_list[1].args[2]['filter'],
                         'from-pub-date:2022-01-01,until-pub-date:2026-12-31')

    def test_keyword_merge_partial(self):
        duplicate = dict(title=['Adsorption'], DOI='10.5555/A1', abstract='<p>Gas</p>')
        with patch('core.explore_search._get', side_effect=[
            {'results': [work(1, 'Adsorption'), work(2, 'other', year=2000)]},
            {'message': {'items': [duplicate]}}, ValueError('HTTP 429')
        ]):
            r = search(dict(query='Adsorption', sources=['openalex', 'crossref', 's2'],
                            openalex_api_key='secret-test', year_from=2020))
        self.assertEqual(r['total'], 1)
        self.assertEqual(r['papers'][0]['abstract'], 'Gas')
        self.assertEqual(r['papers'][0]['sources'], ['crossref', 'openalex'])
        self.assertIn('429', r['warnings'][0])
        self.assertNotIn('secret-test', str(r))

    def test_seed_doi_and_title(self):
        seed = work(1, 'Ethane/ethylene separation', [4, 5])
        cites = work(2, 'Ethane/ethylene separation in MOFs', [1, 5])
        other = work(4, 'Oxygen conversion')
        for query, record in [('https://doi.org/10.5555/A1', seed), (seed['title'], {'results': [seed]})]:
            with patch('core.explore_search._get', side_effect=[
                record, {'results': [cites]}, {'results': [other]}, {'results': [seed, cites]}
            ]):
                r = search(dict(mode='similar', query=query, sources=['openalex']))
            first, second = r['papers']
            self.assertEqual(first['shared_refs'], 1)
            self.assertTrue(first['cites_seed'])
            self.assertTrue(second['in_seed_refs'])
            self.assertGreater(first['score'], second['score'])
            self.assertNotIn('_refs', first)

    def test_research_expands(self):
        seed = work(1, 'Ethane separation')
        with patch('core.explore_search._get', side_effect=[
            {'results': [seed]}, {'results': [work(3, 'Ethane in gas', [1])]}
        ]):
            r = search(dict(mode='research', query='乙烷分离', keywords='ethane separation', sources=['openalex']))
        self.assertEqual(r['total'], 2)
        self.assertEqual(r['seed']['doi'], '10.5555/a1')
        self.assertTrue(r['papers'][1]['cites_seed'])

    def test_seed_mismatch_and_failure(self):
        with patch('core.explore_search._get', return_value=work(2, 'Other')):
            with self.assertRaises(ValueError):
                search(dict(mode='similar', query='10.5555/a1', sources=['openalex']))
        with patch('core.explore_search._get', side_effect=ValueError('HTTP 503')):
            with self.assertRaisesRegex(ValueError, '503'):
                search(dict(query='ethane'))

    def test_pdf(self):
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz
        with fitz.open() as doc:
            page = doc.new_page()
            page.insert_text((32, 32), 'doi:10.5555/A1.')
            self.assertEqual(pdf_doi(doc.tobytes()), '10.5555/a1')
            page.insert_text((32, 64), 'doi:10.5555/A2.')
            with self.assertRaises(ValueError):
                pdf_doi(doc.tobytes())

    def test_key_sent_only_to_openalex(self):
        with patch('core.explore_search.requests.get') as get:
            response = get.return_value.__enter__.return_value
            response.status_code = 200
            response.json.side_effect = [{'results': []}, {'message': {'items': []}}]
            result = search(dict(query='adsorption', openalex_api_key='secret-test'))
            self.assertEqual(get.call_args_list[0].kwargs['params']['api_key'], 'secret-test')
            self.assertNotIn('secret-test', str(get.call_args_list[1]))
            self.assertNotIn('secret-test', str(result))

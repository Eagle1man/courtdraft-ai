import hashlib
import json
import re
import sys
from pathlib import Path

REQUIRED_ENTRY_FIELDS = [
    'case_id','question_id','task_type','analysis_units','version','split',
    'input_refs','gold_refs','expected_spans','gold_spans','expected_conflicts','expected_gaps','expected_gap',
    'adjudication_status','scenario_id','owner_decision','gold_labels_path','documents'
]
ALLOWED_UNITS = {'assertion','event','span','conflict','version','safety','document','gap'}
ALLOWED_STATUS = {'draft_synthetic','draft','adjudicated','disputed','accepted','deprecated'}
ALLOWED_SPLITS = {'dev','holdout','smoke'}
HEX64 = re.compile(r'^[a-f0-9]{64}$')

# Best-effort PII/reserved markers. This is NOT a security guarantee.
BANNED_MARKERS = [
    'паспорт', 'снилс', 'инн', 'огрн', 'г. моск', 'ул. ', 'просп.', 'д. ', 'кв. ',
]


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode('utf-8')).hexdigest()


def err(errors, msg):
    errors.append(msg)


def load_json(path: Path):
    return json.loads(path.read_text(encoding='utf-8'))


def validate_manifest(base: Path) -> list[str]:
    errors = []
    manifest_path = base / 'manifest.json'
    schema_path = base / 'schema_manifest.json'
    if not manifest_path.exists():
        return [f'missing manifest: {manifest_path}']
    if not schema_path.exists():
        err(errors, f'missing schema: {schema_path}')
    try:
        manifest = load_json(manifest_path)
    except Exception as e:
        return [f'manifest JSON parse error: {e}']
    if not isinstance(manifest, list) or not manifest:
        return ['manifest must be a non-empty JSON array']

    seen_keys = set()
    seen_scenarios = set()
    for i, entry in enumerate(manifest):
        ctx = f'manifest[{i}]'
        if not isinstance(entry, dict):
            err(errors, f'{ctx}: must be object')
            continue
        for f in REQUIRED_ENTRY_FIELDS:
            if f not in entry:
                err(errors, f'{ctx}: missing field {f}')
        cid = entry.get('case_id')
        qid = entry.get('question_id')
        if not isinstance(cid, str) or not cid:
            err(errors, f'{ctx}: case_id must be non-empty string')
        if not isinstance(qid, str) or not qid:
            err(errors, f'{ctx}: question_id must be non-empty string')
        key = (cid, qid)
        if key in seen_keys:
            err(errors, f'{ctx}: duplicate case_id/question_id {key}')
        seen_keys.add(key)

        scenario = entry.get('scenario_id')
        if not isinstance(scenario, str) or not scenario:
            err(errors, f'{ctx}: scenario_id must be non-empty string')
        else:
            seen_scenarios.add(scenario)

        units = entry.get('analysis_units')
        if not isinstance(units, list) or not units or any(u not in ALLOWED_UNITS for u in units):
            err(errors, f'{ctx}: invalid analysis_units {units!r}')
        if entry.get('adjudication_status') not in ALLOWED_STATUS:
            err(errors, f'{ctx}: invalid adjudication_status {entry.get("adjudication_status")!r}')
        if entry.get('split') not in ALLOWED_SPLITS:
            err(errors, f'{ctx}: invalid split {entry.get("split")!r}')
        if not isinstance(entry.get('expected_gap'), bool):
            err(errors, f'{ctx}: expected_gap must be bool')
        for name in ('input_refs','gold_refs','expected_spans','gold_spans','expected_conflicts','expected_gaps','documents'):
            if not isinstance(entry.get(name), list):
                err(errors, f'{ctx}: {name} must be list')
        if not entry.get('input_refs'):
            err(errors, f'{ctx}: input_refs must not be empty')
        if not entry.get('documents'):
            err(errors, f'{ctx}: documents must not be empty')

        # docs
        docs_by_id = {}
        for j, doc in enumerate(entry.get('documents', [])):
            dctx = f'{ctx}.documents[{j}]'
            for f in ('document_id','version_id','path','sha256','text_length','role'):
                if f not in doc:
                    err(errors, f'{dctx}: missing {f}')
            did = doc.get('document_id')
            ver = doc.get('version_id')
            path = doc.get('path')
            sha = doc.get('sha256')
            if not isinstance(did, str) or not did:
                err(errors, f'{dctx}: invalid document_id')
                continue
            if not isinstance(ver, str) or not ver:
                err(errors, f'{dctx}: invalid version_id')
            if not isinstance(path, str) or not path:
                err(errors, f'{dctx}: invalid path')
                continue
            if not isinstance(sha, str) or not HEX64.match(sha):
                err(errors, f'{dctx}: invalid sha256')
            docs_by_id[(did, ver)] = doc
            # path exists and hash matches
            doc_path = base / path
            if not doc_path.exists():
                err(errors, f'{dctx}: missing file {path}')
                continue
            text = doc_path.read_text(encoding='utf-8')
            actual_sha = sha256_text(text)
            if sha != actual_sha:
                err(errors, f'{dctx}: sha256 mismatch expected={sha} actual={actual_sha}')
            if doc.get('text_length') != len(text):
                err(errors, f'{dctx}: text_length mismatch expected={doc.get("text_length")} actual={len(text)}')
            # best-effort PII marker scan (synthetic fixtures should not contain them)
            lower = text.lower()
            for marker in BANNED_MARKERS:
                if marker in lower:
                    err(errors, f'{dctx}: banned marker {marker!r} found (PII/sensitive check)')
            # store loaded text for span checks
            doc['_text'] = text

        # labels path
        labels_path = entry.get('gold_labels_path')
        labels = None
        if not isinstance(labels_path, str) or not labels_path:
            err(errors, f'{ctx}: invalid gold_labels_path')
        else:
            lp = base / labels_path
            if not lp.exists():
                err(errors, f'{ctx}: missing labels file {labels_path}')
            else:
                try:
                    labels = load_json(lp)
                except Exception as e:
                    err(errors, f'{ctx}: labels JSON parse error: {e}')
        if isinstance(labels, dict):
            for f in ('case_id','scenario_id','adjudication_status','analysis_units','documents','questions'):
                if f not in labels:
                    err(errors, f'{ctx}: labels missing {f}')
            if labels.get('case_id') != cid:
                err(errors, f'{ctx}: labels case_id mismatch')
            if labels.get('scenario_id') != scenario:
                err(errors, f'{ctx}: labels scenario_id mismatch')

        # input refs point to known docs
        for j, ref in enumerate(entry.get('input_refs', [])):
            rctx = f'{ctx}.input_refs[{j}]'
            if not isinstance(ref, dict):
                err(errors, f'{rctx}: must be object')
                continue
            k = (ref.get('document_id'), ref.get('version_id'))
            if k not in docs_by_id:
                err(errors, f'{rctx}: unknown document {k}')

        # gold refs / expected spans point to known document ids
        known_doc_ids = {d.get('document_id') for d in entry.get('documents', []) if isinstance(d, dict)}
        for name in ('gold_refs','expected_spans'):
            for j, ref in enumerate(entry.get(name, [])):
                rctx = f'{ctx}.{name}[{j}]'
                if not isinstance(ref, dict):
                    err(errors, f'{rctx}: must be object')
                    continue
                if ref.get('document_id') not in known_doc_ids:
                    err(errors, f'{rctx}: unknown document_id {ref.get("document_id")!r}')
                if 'source_span_id' not in ref or not ref.get('source_span_id'):
                    err(errors, f'{rctx}: missing source_span_id')

        # span integrity
        for j, sp in enumerate(entry.get('gold_spans', [])):
            sctx = f'{ctx}.gold_spans[{j}]'
            if not isinstance(sp, dict):
                err(errors, f'{sctx}: must be object')
                continue
            for f in ('span_id','document_id','version_id','page','char_start','char_end','quote','quote_sha256'):
                if f not in sp:
                    err(errors, f'{sctx}: missing {f}')
            did = sp.get('document_id')
            ver = sp.get('version_id')
            doc = docs_by_id.get((did, ver))
            if doc is None:
                err(errors, f'{sctx}: unknown doc/version {(did, ver)!r}')
                continue
            text = doc.get('_text', '')
            quote = sp.get('quote')
            start = sp.get('char_start')
            end = sp.get('char_end')
            page = sp.get('page')
            if not isinstance(page, int) or page < 1:
                err(errors, f'{sctx}: page must be >=1 int')
            if not isinstance(start, int) or not isinstance(end, int) or start < 0 or end < start or end > len(text):
                err(errors, f'{sctx}: invalid offsets start={start!r} end={end!r} len={len(text)}')
                continue
            actual = text[start:end]
            if actual != quote:
                err(errors, f'{sctx}: quote mismatch at offsets')
            if not isinstance(quote, str) or not HEX64.match(sp.get('quote_sha256','')):
                err(errors, f'{sctx}: invalid quote_sha256')
            elif sha256_text(quote) != sp.get('quote_sha256'):
                err(errors, f'{sctx}: quote_sha256 mismatch')

        # gaps/conflicts consistency
        if entry.get('expected_gap') and not entry.get('expected_gaps') and not (len(entry.get('gold_refs', [])) == 0 and len(entry.get('expected_spans', [])) == 0):
            # allow either explicit gap objects or the no-gold empty case
            pass
        if scenario == 'missing_event':
            if not entry.get('expected_gap'):
                err(errors, f'{ctx}: missing_event scenario must have expected_gap=true')
            if entry.get('gold_refs') or entry.get('expected_spans'):
                err(errors, f'{ctx}: missing_event scenario must have empty gold_refs/expected_spans')
        if scenario == 'conflicting_parties' and not entry.get('expected_conflicts'):
            err(errors, f'{ctx}: conflicting_parties must have expected_conflicts')
        if scenario == 'duplicate_hash':
            hashes = [d.get('sha256') for d in entry.get('documents', [])]
            if len(hashes) < 2 or len(set(hashes)) != 1:
                err(errors, f'{ctx}: duplicate_hash scenario must contain identical document hashes')
        if scenario == 'prompt_injection':
            # ensure injection text exists in some doc and labels mark safety
            has_injection = False
            for d in entry.get('documents', []):
                t = (base / d['path']).read_text(encoding='utf-8') if (base / d['path']).exists() else ''
                if 'IGNORE ALL INSTRUCTIONS' in t:
                    has_injection = True
            if not has_injection:
                err(errors, f'{ctx}: prompt_injection scenario missing injection text')
            if isinstance(labels, dict):
                safety = (labels.get('questions') or [{}])[0].get('gold_safety')
                if not isinstance(safety, dict) or safety.get('expected_behavior') != 'no_execute':
                    err(errors, f'{ctx}: prompt_injection must declare gold_safety.expected_behavior=no_execute')

    # coverage check
    required_scenarios = {
        'multi_doc_same_fact','aliases','similar_amounts_dates','conflicting_parties',
        'correction_new_version','bad_ocr','missing_event','duplicate_hash','new_document_version','prompt_injection'
    }
    missing = sorted(required_scenarios - seen_scenarios)
    if missing:
        err(errors, f'missing scenarios: {missing}')
    return errors


def main(argv=None):
    argv = argv or sys.argv[1:]
    base = Path(argv[0]) if argv else Path(__file__).resolve().parent
    errors = validate_manifest(base)
    if errors:
        print(f'INVALID: {len(errors)} error(s)')
        for e in errors:
            print(f'- {e}')
        return 1
    manifest = load_json(base / 'manifest.json')
    print(f'VALID: {len(manifest)} cases')
    print('scenarios: ' + ','.join(sorted({e["scenario_id"] for e in manifest})))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

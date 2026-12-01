from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

SUPPLIER_SLUG = "president-safety"
SUPPLIER_NAME = "President Safety"

SCHEMA = """
CREATE TABLE IF NOT EXISTS supplier_catalog_imports (
  run_id TEXT PRIMARY KEY,
  supplier_slug TEXT NOT NULL,
  source_kind TEXT NOT NULL,
  source_path TEXT NOT NULL,
  source_sha256 TEXT NOT NULL,
  source_exported_at TEXT,
  row_count INTEGER NOT NULL,
  family_count INTEGER NOT NULL,
  started_at TEXT NOT NULL,
  completed_at TEXT,
  status TEXT NOT NULL CHECK(status IN ('running','completed','failed')),
  error_message TEXT
);
CREATE INDEX IF NOT EXISTS idx_supplier_imports_supplier_time
  ON supplier_catalog_imports(supplier_slug, started_at DESC);

CREATE TABLE IF NOT EXISTS supplier_catalog_families (
  supplier_slug TEXT NOT NULL,
  external_product_id TEXT NOT NULL,
  product_number TEXT,
  title TEXT NOT NULL,
  brand TEXT,
  category TEXT,
  group_name TEXT,
  subgroup TEXT,
  raw_tags_json TEXT NOT NULL,
  source_updated_at TEXT,
  active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
  last_seen_run_id TEXT NOT NULL,
  coverage_status TEXT NOT NULL CHECK(coverage_status IN ('complete','partial','fully_missing')),
  matched_skus INTEGER NOT NULL,
  missing_skus INTEGER NOT NULL,
  queue_state TEXT NOT NULL,
  queue_reason TEXT,
  barcode_conflicts INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (supplier_slug, external_product_id),
  FOREIGN KEY(last_seen_run_id) REFERENCES supplier_catalog_imports(run_id)
);
CREATE INDEX IF NOT EXISTS idx_supplier_families_queue
  ON supplier_catalog_families(supplier_slug, queue_state, coverage_status, brand, category);

CREATE TABLE IF NOT EXISTS supplier_catalog_variants (
  supplier_slug TEXT NOT NULL,
  sku TEXT NOT NULL,
  ean TEXT,
  external_product_id TEXT NOT NULL,
  external_variation_id TEXT,
  variation_title TEXT,
  source_title TEXT NOT NULL,
  source_description TEXT,
  brand TEXT,
  category TEXT,
  group_name TEXT,
  subgroup TEXT,
  wholesale_cost_eur REAL,
  retail_price_eur REAL,
  supplier_quantity_raw INTEGER NOT NULL,
  sold_in_multiples_of INTEGER,
  unit_description TEXT,
  image_url TEXT,
  source_created_at TEXT,
  source_updated_at TEXT,
  source_exported_at TEXT,
  dropped INTEGER NOT NULL DEFAULT 0 CHECK(dropped IN (0,1)),
  active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
  last_seen_run_id TEXT NOT NULL,
  coverage_status TEXT NOT NULL CHECK(coverage_status IN ('present','missing','conflict')),
  disposition TEXT NOT NULL CHECK(disposition IN ('existing_present','existing_backfill','missing_create','identity_conflict')),
  blocker_reason TEXT,
  raw_json TEXT NOT NULL,
  shopify_product_id TEXT,
  shopify_variant_id TEXT,
  shopify_inventory_item_id TEXT,
  shopify_handle TEXT,
  shopify_verified_at TEXT,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (supplier_slug, sku),
  FOREIGN KEY (supplier_slug, external_product_id)
    REFERENCES supplier_catalog_families(supplier_slug, external_product_id),
  FOREIGN KEY(last_seen_run_id) REFERENCES supplier_catalog_imports(run_id)
);
CREATE INDEX IF NOT EXISTS idx_supplier_variants_family
  ON supplier_catalog_variants(supplier_slug, external_product_id);
CREATE INDEX IF NOT EXISTS idx_supplier_variants_disposition
  ON supplier_catalog_variants(supplier_slug, disposition, supplier_quantity_raw DESC);
CREATE INDEX IF NOT EXISTS idx_supplier_variants_ean
  ON supplier_catalog_variants(supplier_slug, ean);

CREATE TABLE IF NOT EXISTS supplier_catalog_queue (
  supplier_slug TEXT NOT NULL,
  external_product_id TEXT NOT NULL,
  queue_kind TEXT NOT NULL CHECK(queue_kind IN ('variant_backfill','product_create','blocked_review')),
  priority TEXT NOT NULL CHECK(priority IN ('P1','P2','P3','P4','BLOCKED')),
  state TEXT NOT NULL CHECK(state IN ('candidate','blocked','completed','parked')),
  missing_skus INTEGER NOT NULL,
  supplier_stock_total INTEGER NOT NULL,
  ready_fields INTEGER NOT NULL CHECK(ready_fields IN (0,1)),
  blocker_count INTEGER NOT NULL DEFAULT 0,
  payload_json TEXT NOT NULL,
  last_seen_run_id TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (supplier_slug, external_product_id),
  FOREIGN KEY (supplier_slug, external_product_id)
    REFERENCES supplier_catalog_families(supplier_slug, external_product_id),
  FOREIGN KEY(last_seen_run_id) REFERENCES supplier_catalog_imports(run_id)
);
CREATE INDEX IF NOT EXISTS idx_supplier_queue_priority
  ON supplier_catalog_queue(supplier_slug, state, priority, supplier_stock_total DESC);

CREATE TABLE IF NOT EXISTS supplier_catalog_batches (
  batch_id TEXT PRIMARY KEY,
  supplier_slug TEXT NOT NULL,
  source_run_id TEXT NOT NULL,
  mode TEXT NOT NULL CHECK(mode IN ('draft-only','live-approved')),
  state TEXT NOT NULL CHECK(state IN ('planned','running','blocked','completed','cancelled')),
  max_items INTEGER NOT NULL CHECK(max_items BETWEEN 1 AND 10),
  created_at TEXT NOT NULL,
  started_at TEXT,
  completed_at TEXT,
  report_json TEXT,
  FOREIGN KEY(source_run_id) REFERENCES supplier_catalog_imports(run_id)
);
CREATE TABLE IF NOT EXISTS supplier_catalog_batch_items (
  batch_id TEXT NOT NULL,
  sequence INTEGER NOT NULL,
  supplier_slug TEXT NOT NULL,
  external_product_id TEXT NOT NULL,
  action TEXT NOT NULL CHECK(action IN ('variant_backfill','product_create')),
  state TEXT NOT NULL CHECK(state IN ('planned','dry_run_green','blocked','draft_created','verified','completed')),
  input_json TEXT NOT NULL,
  precondition_json TEXT,
  result_json TEXT,
  blocker_json TEXT,
  updated_at TEXT NOT NULL,
  PRIMARY KEY(batch_id,sequence),
  UNIQUE(batch_id,external_product_id),
  FOREIGN KEY(batch_id) REFERENCES supplier_catalog_batches(batch_id),
  FOREIGN KEY(supplier_slug, external_product_id) REFERENCES supplier_catalog_families(supplier_slug,external_product_id)
);

CREATE VIEW IF NOT EXISTS president_safety_catalog_queue_v AS
SELECT f.brand, f.title, f.category, f.group_name, f.subgroup,
       f.coverage_status, f.matched_skus, f.missing_skus,
       q.priority, q.state, q.queue_kind, q.supplier_stock_total,
       q.ready_fields, q.blocker_count, f.external_product_id,
       f.source_updated_at
FROM supplier_catalog_families f
JOIN supplier_catalog_queue q
  ON q.supplier_slug=f.supplier_slug AND q.external_product_id=f.external_product_id
WHERE f.supplier_slug='president-safety' AND f.active=1;

CREATE VIEW IF NOT EXISTS president_safety_shopify_batch_candidates_v AS
WITH ranked AS (
  SELECT q.*, f.brand, f.title, f.category, f.group_name, f.subgroup,
         ROW_NUMBER() OVER (ORDER BY CASE q.priority WHEN 'P1' THEN 1 WHEN 'P2' THEN 2 ELSE 9 END, q.supplier_stock_total DESC, q.external_product_id) AS candidate_rank
  FROM supplier_catalog_queue q
  JOIN supplier_catalog_families f ON f.supplier_slug=q.supplier_slug AND f.external_product_id=q.external_product_id
  WHERE q.supplier_slug='president-safety' AND q.state='candidate' AND q.priority IN ('P1','P2') AND q.blocker_count=0
)
SELECT *, CAST((candidate_rank-1)/10 AS INTEGER)+1 AS batch_number FROM ranked;
"""

def now() -> str:
    return datetime.now(timezone.utc).isoformat()

def sha256(path: Path) -> str:
    h=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024), b''): h.update(chunk)
    return h.hexdigest()

def jsonl(path: Path) -> list[dict]:
    out=[]
    with path.open(encoding='utf-8') as f:
        for n,line in enumerate(f,1):
            if line.strip():
                try: out.append(json.loads(line))
                except Exception as e: raise ValueError(f'{path}:{n}: {e}') from e
    return out

def first_tag(row: dict, key: str) -> str | None:
    vals=(row.get('catalog_tags') or {}).get(key) or []
    return str(vals[0]).strip() if vals else None

def _apply_schema(con: sqlite3.Connection) -> None:
    con.executescript(SCHEMA)
    existing={r[1] for r in con.execute('PRAGMA table_info(supplier_catalog_variants)')}
    for name in ('shopify_product_id','shopify_variant_id','shopify_inventory_item_id','shopify_handle','shopify_verified_at'):
        if name not in existing:
            con.execute(f'ALTER TABLE supplier_catalog_variants ADD COLUMN {name} TEXT')


def ensure_schema(db_path: Path) -> None:
    db_path=Path(db_path);db_path.parent.mkdir(parents=True,exist_ok=True)
    con=sqlite3.connect(db_path)
    try:
        con.execute('PRAGMA foreign_keys=ON');_apply_schema(con);con.commit()
    finally:con.close()

def import_catalog(db_path: Path, source: Path, missing_path: Path, partial_path: Path, conflicts_path: Path) -> dict:
    source_rows=jsonl(source); missing=jsonl(missing_path); partial=jsonl(partial_path)
    conflicts=json.loads(conflicts_path.read_text(encoding='utf-8'))
    if len(source_rows)<45000: raise ValueError(f'complete-catalog guard: {len(source_rows)} < 45000')
    skus=[str(x.get('sku') or '').strip() for x in source_rows]
    if '' in skus or len(skus)!=len(set(skus)): raise ValueError('missing or duplicate source SKU')
    product_ids=[str(x.get('product_id') or '').strip() for x in source_rows]
    if '' in product_ids: raise ValueError('missing product_id')
    required=('upc','product_title','wholesale_cost','retail_price','president_quantity_raw','exported_at')
    for i,r in enumerate(source_rows,1):
        absent=[k for k in required if r.get(k) is None or r.get(k)=='']
        if absent: raise ValueError(f'source row {i} {r.get("sku")}: missing {absent}')
    exported={r.get('exported_at') for r in source_rows}
    if len(exported)!=1: raise ValueError(f'inconsistent exported_at values: {len(exported)}')
    missing_by={x['productId']:x for x in missing}; partial_by={x['productId']:x for x in partial}
    if set(missing_by)&set(partial_by): raise ValueError('family in both missing and partial queues')
    conflict_by={x['sourceSku']:x for x in conflicts}
    rows_by_family={}
    for r in source_rows: rows_by_family.setdefault(str(r['product_id']),[]).append(r)
    run_id=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:8]
    started=now(); digest=sha256(source)
    db_path.parent.mkdir(parents=True,exist_ok=True)
    con=sqlite3.connect(db_path); con.row_factory=sqlite3.Row
    try:
        con.execute('PRAGMA foreign_keys=ON'); con.execute('PRAGMA busy_timeout=10000')
        _apply_schema(con)
        with con:
            con.execute("INSERT INTO supplier_catalog_imports(run_id,supplier_slug,source_kind,source_path,source_sha256,source_exported_at,row_count,family_count,started_at,status) VALUES(?,?,?,?,?,?,?,?,?,?)",(run_id,SUPPLIER_SLUG,'president_safety_authenticated_elastic',str(source),digest,next(iter(exported)),len(source_rows),len(rows_by_family),started,'running'))
            con.execute("UPDATE supplier_catalog_families SET active=0 WHERE supplier_slug=?",(SUPPLIER_SLUG,))
            con.execute("UPDATE supplier_catalog_variants SET active=0 WHERE supplier_slug=?",(SUPPLIER_SLUG,))
            queue_counts={'P1':0,'P2':0,'P3':0,'P4':0,'BLOCKED':0}
            disposition_counts={}
            for pid,rows in rows_by_family.items():
                sample=rows[0]; part=partial_by.get(pid); miss=missing_by.get(pid)
                if part: family_cov='partial'; matched=int(part['matched']); missing_count=int(part['missing'])
                elif miss: family_cov='fully_missing'; matched=0; missing_count=len(rows)
                else: family_cov='complete'; matched=len(rows); missing_count=0
                missing_skus=set()
                if part: missing_skus={x['sku'] for x in part['rows'] if not x.get('hits')}
                elif miss: missing_skus={x['sku'] for x in rows}
                family_conflicts=sum(1 for x in rows if x['sku'] in conflict_by)
                missing_rows=[x for x in rows if x['sku'] in missing_skus]
                stock=sum(int(x.get('president_quantity_raw') or 0) for x in missing_rows)
                ready=bool(missing_rows) and all(x.get('upc') and x.get('image_url') and float(x.get('wholesale_cost') or 0)>=0 and float(x.get('retail_price') or 0)>0 and not x.get('dropped') for x in missing_rows)
                if family_conflicts: qstate='blocked'; qreason='barcode identity conflict'; priority='BLOCKED'; qkind='blocked_review'
                elif family_cov=='complete': qstate='completed'; qreason='all source SKUs matched in Shopify coverage'; priority=None; qkind=None
                elif family_cov=='partial': qstate='candidate'; qreason='one or more source variants absent from an existing Shopify family'; priority='P1'; qkind='variant_backfill'
                elif stock>0 and ready: qstate='candidate'; qreason='fully missing family with stock and complete commercial/media identity'; priority='P2'; qkind='product_create'
                elif stock>0: qstate='candidate'; qreason='fully missing family with stock; source fields require review'; priority='P3'; qkind='product_create'
                else: qstate='parked'; qreason='no current supplier stock'; priority='P4'; qkind='product_create'
                title=str(sample.get('product_title') or '').strip()
                brand=first_tag(sample,'Merk'); category=first_tag(sample,'Artikelcategorie'); group=first_tag(sample,'Artikelgroep'); subgroup=first_tag(sample,'Artikelsubgroep')
                con.execute("""INSERT INTO supplier_catalog_families(supplier_slug,external_product_id,product_number,title,brand,category,group_name,subgroup,raw_tags_json,source_updated_at,active,last_seen_run_id,coverage_status,matched_skus,missing_skus,queue_state,queue_reason,barcode_conflicts,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(supplier_slug,external_product_id) DO UPDATE SET product_number=excluded.product_number,title=excluded.title,brand=excluded.brand,category=excluded.category,group_name=excluded.group_name,subgroup=excluded.subgroup,raw_tags_json=excluded.raw_tags_json,source_updated_at=excluded.source_updated_at,active=1,last_seen_run_id=excluded.last_seen_run_id,coverage_status=excluded.coverage_status,matched_skus=excluded.matched_skus,missing_skus=excluded.missing_skus,queue_state=excluded.queue_state,queue_reason=excluded.queue_reason,barcode_conflicts=excluded.barcode_conflicts,updated_at=excluded.updated_at""",(SUPPLIER_SLUG,pid,sample.get('product_number'),title,brand,category,group,subgroup,json.dumps(sample.get('catalog_tags') or {},ensure_ascii=False,sort_keys=True),max(str(x.get('product_updated_at') or '') for x in rows),1,run_id,family_cov,matched,missing_count,qstate,qreason,family_conflicts,started))
                for r in rows:
                    sku=str(r['sku']); conflict=conflict_by.get(sku)
                    if conflict: cov='conflict'; disposition='identity_conflict'; blocker=json.dumps(conflict,ensure_ascii=False,sort_keys=True)
                    elif sku in missing_skus: cov='missing'; disposition='existing_backfill' if family_cov=='partial' else 'missing_create'; blocker=None
                    else: cov='present'; disposition='existing_present'; blocker=None
                    disposition_counts[disposition]=disposition_counts.get(disposition,0)+1
                    con.execute("""INSERT INTO supplier_catalog_variants(supplier_slug,sku,ean,external_product_id,external_variation_id,variation_title,source_title,source_description,brand,category,group_name,subgroup,wholesale_cost_eur,retail_price_eur,supplier_quantity_raw,sold_in_multiples_of,unit_description,image_url,source_created_at,source_updated_at,source_exported_at,dropped,active,last_seen_run_id,coverage_status,disposition,blocker_reason,raw_json,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(supplier_slug,sku) DO UPDATE SET ean=excluded.ean,external_product_id=excluded.external_product_id,external_variation_id=excluded.external_variation_id,variation_title=excluded.variation_title,source_title=excluded.source_title,source_description=excluded.source_description,brand=excluded.brand,category=excluded.category,group_name=excluded.group_name,subgroup=excluded.subgroup,wholesale_cost_eur=excluded.wholesale_cost_eur,retail_price_eur=excluded.retail_price_eur,supplier_quantity_raw=excluded.supplier_quantity_raw,sold_in_multiples_of=excluded.sold_in_multiples_of,unit_description=excluded.unit_description,image_url=excluded.image_url,source_created_at=excluded.source_created_at,source_updated_at=excluded.source_updated_at,source_exported_at=excluded.source_exported_at,dropped=excluded.dropped,active=1,last_seen_run_id=excluded.last_seen_run_id,coverage_status=excluded.coverage_status,disposition=excluded.disposition,blocker_reason=excluded.blocker_reason,raw_json=excluded.raw_json,updated_at=excluded.updated_at""",(SUPPLIER_SLUG,sku,str(r.get('upc') or ''),pid,r.get('variation_id'),r.get('variation_title'),str(r.get('product_title') or ''),r.get('product_description'),brand,category,group,subgroup,float(r.get('wholesale_cost') or 0),float(r.get('retail_price') or 0),int(r.get('president_quantity_raw') or 0),int(r.get('sold_in_multiples_of') or 0),r.get('unit_description'),r.get('image_url'),r.get('product_created_at'),r.get('product_updated_at'),r.get('exported_at'),1 if r.get('dropped') else 0,1,run_id,cov,disposition,blocker,json.dumps(r,ensure_ascii=False,sort_keys=True,separators=(',',':')),started))
                if priority:
                    queue_counts[priority]+=1
                    payload={'product_id':pid,'title':title,'brand':brand,'category':category,'group':group,'subgroup':subgroup,'missing_skus':sorted(missing_skus),'source_run_id':run_id,'reason':qreason}
                    con.execute("""INSERT INTO supplier_catalog_queue(supplier_slug,external_product_id,queue_kind,priority,state,missing_skus,supplier_stock_total,ready_fields,blocker_count,payload_json,last_seen_run_id,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(supplier_slug,external_product_id) DO UPDATE SET queue_kind=excluded.queue_kind,priority=excluded.priority,state=excluded.state,missing_skus=excluded.missing_skus,supplier_stock_total=excluded.supplier_stock_total,ready_fields=excluded.ready_fields,blocker_count=excluded.blocker_count,payload_json=excluded.payload_json,last_seen_run_id=excluded.last_seen_run_id,updated_at=excluded.updated_at""",(SUPPLIER_SLUG,pid,qkind,priority,qstate,missing_count,stock,1 if ready else 0,family_conflicts,json.dumps(payload,ensure_ascii=False,sort_keys=True),run_id,started))
                else:
                    con.execute("DELETE FROM supplier_catalog_queue WHERE supplier_slug=? AND external_product_id=?",(SUPPLIER_SLUG,pid))
            con.execute("UPDATE supplier_catalog_imports SET completed_at=?, status='completed' WHERE run_id=?",(now(),run_id))
        return verify(db_path,run_id)
    except Exception as e:
        try:
            con.execute("UPDATE supplier_catalog_imports SET completed_at=?,status='failed',error_message=? WHERE run_id=?",(now(),str(e),run_id));con.commit()
        except Exception: pass
        raise
    finally: con.close()

def verify(db_path: Path, run_id: str | None=None) -> dict:
    con=sqlite3.connect(f'file:{db_path}?mode=ro',uri=True);con.row_factory=sqlite3.Row
    try:
        qc=con.execute('PRAGMA quick_check').fetchone()[0]
        if run_id is None:
            r=con.execute("SELECT run_id FROM supplier_catalog_imports WHERE supplier_slug=? AND status='completed' ORDER BY completed_at DESC LIMIT 1",(SUPPLIER_SLUG,)).fetchone()
            if not r: raise ValueError('no completed President Safety import')
            run_id=r['run_id']
        imp=dict(con.execute("SELECT * FROM supplier_catalog_imports WHERE run_id=?",(run_id,)).fetchone())
        counts={}
        for name,q in {'families':"SELECT count(*) FROM supplier_catalog_families WHERE supplier_slug=? AND active=1",'variants':"SELECT count(*) FROM supplier_catalog_variants WHERE supplier_slug=? AND active=1",'queue':"SELECT count(*) FROM supplier_catalog_queue WHERE supplier_slug=?",'conflicts':"SELECT count(*) FROM supplier_catalog_variants WHERE supplier_slug=? AND disposition='identity_conflict'"}.items(): counts[name]=con.execute(q,(SUPPLIER_SLUG,)).fetchone()[0]
        priorities={r['priority']:r['n'] for r in con.execute("SELECT priority,count(*) n FROM supplier_catalog_queue WHERE supplier_slug=? GROUP BY priority",(SUPPLIER_SLUG,))}
        dispositions={r['disposition']:r['n'] for r in con.execute("SELECT disposition,count(*) n FROM supplier_catalog_variants WHERE supplier_slug=? AND active=1 GROUP BY disposition",(SUPPLIER_SLUG,))}
        if qc!='ok' or counts['variants']!=imp['row_count'] or counts['families']!=imp['family_count']: raise ValueError(f'verification failed: qc={qc} counts={counts} import={imp}')
        products_count=con.execute('SELECT count(*) FROM products').fetchone()[0]
        return {'status':'green','quick_check':qc,'import':imp,'counts':counts,'priorities':priorities,'dispositions':dispositions,'products_table_untouched_count':products_count}
    finally: con.close()

def plan_next_batch(db_path: Path, priority: str='P1', limit: int=10, mode: str='draft-only') -> dict:
    if priority not in ('P1','P2'): raise ValueError('only P1/P2 can be planned')
    if not 1 <= limit <= 10: raise ValueError('batch limit must be 1..10')
    con=sqlite3.connect(db_path);con.row_factory=sqlite3.Row
    try:
        con.execute('PRAGMA foreign_keys=ON');con.execute('PRAGMA busy_timeout=10000');_apply_schema(con)
        rows=con.execute("""SELECT q.*,f.title,f.brand,f.category,f.group_name,f.subgroup,f.coverage_status,f.matched_skus,f.source_updated_at FROM supplier_catalog_queue q JOIN supplier_catalog_families f ON f.supplier_slug=q.supplier_slug AND f.external_product_id=q.external_product_id WHERE q.supplier_slug=? AND q.priority=? AND q.state='candidate' AND q.blocker_count=0 AND NOT EXISTS (SELECT 1 FROM supplier_catalog_batch_items bi JOIN supplier_catalog_batches b ON b.batch_id=bi.batch_id WHERE bi.supplier_slug=q.supplier_slug AND bi.external_product_id=q.external_product_id AND b.state IN ('planned','running','blocked','completed')) ORDER BY q.supplier_stock_total DESC,q.external_product_id LIMIT ?""",(SUPPLIER_SLUG,priority,limit)).fetchall()
        if not rows: raise ValueError(f'no unplanned {priority} candidates')
        source_run_ids={r['last_seen_run_id'] for r in rows}
        if len(source_run_ids)!=1: raise ValueError('candidate source runs differ')
        batch_id='ps-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:8]
        created=now()
        with con:
            con.execute("INSERT INTO supplier_catalog_batches(batch_id,supplier_slug,source_run_id,mode,state,max_items,created_at) VALUES(?,?,?,?,?,?,?)",(batch_id,SUPPLIER_SLUG,next(iter(source_run_ids)),mode,'planned',limit,created))
            for i,r in enumerate(rows,1):
                variants=[dict(x) for x in con.execute("SELECT sku,ean,external_variation_id,variation_title,wholesale_cost_eur,retail_price_eur,supplier_quantity_raw,sold_in_multiples_of,unit_description,image_url,coverage_status,disposition,blocker_reason FROM supplier_catalog_variants WHERE supplier_slug=? AND external_product_id=? ORDER BY sku",(SUPPLIER_SLUG,r['external_product_id']))]
                payload={'queue':dict(r),'variants':variants}
                con.execute("INSERT INTO supplier_catalog_batch_items(batch_id,sequence,supplier_slug,external_product_id,action,state,input_json,updated_at) VALUES(?,?,?,?,?,?,?,?)",(batch_id,i,SUPPLIER_SLUG,r['external_product_id'],r['queue_kind'],'planned',json.dumps(payload,ensure_ascii=False,sort_keys=True),created))
        return {'status':'planned','batch_id':batch_id,'mode':mode,'priority':priority,'items':[{'sequence':i,'external_product_id':r['external_product_id'],'title':r['title'],'brand':r['brand'],'action':r['queue_kind'],'missing_skus':r['missing_skus'],'supplier_stock_total':r['supplier_stock_total']} for i,r in enumerate(rows,1)]}
    finally:con.close()

def main():
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest='cmd',required=True)
    i=sub.add_parser('import');i.add_argument('--db',type=Path,required=True);i.add_argument('--source',type=Path,required=True);i.add_argument('--missing',type=Path,required=True);i.add_argument('--partial',type=Path,required=True);i.add_argument('--conflicts',type=Path,required=True)
    v=sub.add_parser('verify');v.add_argument('--db',type=Path,required=True);v.add_argument('--run-id')
    pb=sub.add_parser('plan-batch');pb.add_argument('--db',type=Path,required=True);pb.add_argument('--priority',choices=['P1','P2'],default='P1');pb.add_argument('--limit',type=int,default=10);pb.add_argument('--mode',choices=['draft-only','live-approved'],default='draft-only')
    a=p.parse_args()
    if a.cmd=='import':out=import_catalog(a.db,a.source,a.missing,a.partial,a.conflicts)
    elif a.cmd=='verify':out=verify(a.db,a.run_id)
    else:out=plan_next_batch(a.db,a.priority,a.limit,a.mode)
    print(json.dumps(out,ensure_ascii=False,indent=2,sort_keys=True))
if __name__=='__main__': main()

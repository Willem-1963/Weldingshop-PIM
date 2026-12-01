from __future__ import annotations

import sqlite3
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QLineEdit,QComboBox,QTableWidget,QTableWidgetItem,QHeaderView
from app.core.database import DATABASE_PATH

class SupplierCatalogBrowser(QWidget):
    def __init__(self):
        super().__init__();layout=QVBoxLayout(self);top=QHBoxLayout()
        self.summary=QLabel('President Safety-catalogus');self.search=QLineEdit();self.search.setPlaceholderText('Zoek merk, product, categorie of extern product-ID...')
        self.priority=QComboBox();self.priority.addItems(['Alle prioriteiten','P1','P2','P3','P4','BLOCKED'])
        top.addWidget(self.summary);top.addWidget(self.search,1);top.addWidget(self.priority);layout.addLayout(top)
        self.table=QTableWidget(0,9);self.table.setHorizontalHeaderLabels(['Prioriteit','Status','Merk','Product','Categorie','Groep','Ontbrekend','Voorraad','Product-ID']);self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents);self.table.horizontalHeader().setSectionResizeMode(3,QHeaderView.Stretch);layout.addWidget(self.table,1)
        self.search.textChanged.connect(self.load);self.priority.currentTextChanged.connect(self.load);self.load()
    def load(self,*_):
        q=self.search.text().strip();prio=self.priority.currentText();where=['1=1'];args=[]
        if q: where.append('(brand LIKE ? OR title LIKE ? OR category LIKE ? OR group_name LIKE ? OR external_product_id LIKE ?)');args += [f'%{q}%']*5
        if prio!='Alle prioriteiten':where.append('priority=?');args.append(prio)
        con=sqlite3.connect(f'file:{DATABASE_PATH}?mode=ro',uri=True);con.row_factory=sqlite3.Row
        try:
            total=con.execute("SELECT count(*) FROM supplier_catalog_variants WHERE supplier_slug='president-safety' AND active=1").fetchone()[0]
            queued=con.execute("SELECT count(*) FROM supplier_catalog_queue WHERE supplier_slug='president-safety'").fetchone()[0]
            sql = "SELECT * FROM president_safety_catalog_queue_v WHERE " + " AND ".join(where) + " ORDER BY CASE priority WHEN 'BLOCKED' THEN 0 WHEN 'P1' THEN 1 WHEN 'P2' THEN 2 WHEN 'P3' THEN 3 ELSE 4 END, supplier_stock_total DESC, title LIMIT 2000"
            rows=con.execute(sql,args).fetchall()
        except sqlite3.OperationalError:
            total=queued=0;rows=[]
        finally:con.close()
        self.summary.setText(f'President Safety: {total:,} SKU’s · {queued:,} wachtrij-families'.replace(',','.'))
        self.table.setRowCount(len(rows))
        for i,r in enumerate(rows):
            vals=[r['priority'],r['state'],r['brand'],r['title'],r['category'],r['group_name'],r['missing_skus'],r['supplier_stock_total'],r['external_product_id']]
            for j,v in enumerate(vals):self.table.setItem(i,j,QTableWidgetItem('' if v is None else str(v)))

"""Rescue sicuro pending matching: solo candidato unico, mai conflitti.

Regole: normalizzazione accenti/punteggiatura, alias brand noti,
rimozione token genere/formato/concentrazione dal nome, token-subset.
Gate duri: concentrazione esplicita retailer == variante (se entrambe note),
formato esplicito == variante, brand compatibile, candidato unico.
Mai promuovere da qui: restituisce proposta per canonical_matching.
"""
from __future__ import annotations
import re, unicodedata
BRAND_ALIASES={"christian dior":"dior","giorgio armani":"armani","hugo boss":"boss","yves saint laurent":"ysl"}
DROP={"man","woman","men","women","homme","femme","uomo","donna","spray","vapo","vaporisateur","eau","de","parfum","toilette","cologne","edp","edt","edc","extrait","perfume","profumo","ml"}
def norm(s):
    s=unicodedata.normalize("NFKD",str(s or "")).encode("ascii","ignore").decode().lower()
    s=re.sub(r"[^a-z0-9]+"," ",s).strip()
    return BRAND_ALIASES.get(s,s)
def tokens(s): return {t for t in norm(s).split() if t not in DROP and not t.isdigit()}
def propose(retailer, variants):
    """retailer/variants: dict brand,name,concentration,size_ml,id"""
    rt=tokens(retailer.get("name")); rb=norm(retailer.get("brand"))
    hits=[]
    for v in variants:
        if rb and norm(v.get("brand")) and rb!=norm(v.get("brand")): continue
        rc,vc=norm(retailer.get("concentration")),norm(v.get("concentration"))
        if rc and vc and rc!=vc: continue
        if retailer.get("size_ml") and v.get("size_ml") and int(retailer["size_ml"])!=int(v["size_ml"]): continue
        vt=tokens(v.get("name"))
        if rt and vt and (rt<=vt or vt<=rt): hits.append(v)
    if len(hits)==1: return {"status":"propose","variant_id":hits[0].get("id"),"reason":"unique_token_subset"}
    return {"status":"pending","variant_id":None,"reason":"ambiguous" if hits else "no_candidate","candidates":len(hits)}

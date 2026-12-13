# Fix seed_state JSONDecodeError "Extra data"

Causa: `_seed_state_get` faceva `json.loads(row)` senza guardia; un valore
`automation_state` non singolo documento JSON (concatenato/legacy) crashava
il deploy.

Fix: `parse_state_value` in `seed_incremental.py`, lettura tollerante.
Valore corrotto/Extra data/troncato/vuoto/bytes invalidi => `None` =>
seed completo (mai skip indovinato), warning `SEED_STATE_WARNING` su
stderr, e l'upsert dopo il seed riuscito sovrascrive/ripara la riga.
Forme valide: dict/list già parsati, testo JSON, JSON doppiamente
codificato (srotolato), bytes, fingerprint plain senza virgolette.

Nota base: staging derivato da `deploy-fast/backend/scripts/seed_catalog.py`
(allineato PR #1197) rinominato `seed_canonical_from_legacy.py` come da
task; verificare diff vs main prima dell'upload e trapiantare solo il
diff `_seed_state_get` + import se main è avanzato.

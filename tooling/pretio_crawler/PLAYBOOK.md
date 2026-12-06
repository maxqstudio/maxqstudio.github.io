# Pretio Daily Crawler & LLM Operator Playbook

Panduan teknis lengkap dan kumpulan prompt siap pakai untuk mengelola **Product Highlights (v1 + v2)** dan **Catalog Promo** di `maxqstudio/maxqstudio.github.io`.

---

## 1. Arsitektur Kerja (Ringkas)

```text
[GitHub Actions Cron — 09:17 & 21:17 WITA]  (Rp 0 biaya LLM)
  └─ python -m tooling.pretio_crawler.runner
       ├─ Jalankan setiap adapter di tooling/pretio_crawler/adapters/
       │    (terisolasi: 1 error TIDAK menggagalkan adapter lain)
       ├─ Filter diskon valid (promo < normal, non-UVP) & hapus expired
       ├─ Tulis v1: pretio/promos/highlights/<CC>.json + index.json (nasional saja)
       ├─ Tulis v2: pretio/promos/highlights/v2/<CC>.json + index.json (nasional + regional)
       ├─ Validasi ketat: validate.py --strict-expiry & --validate-v2-only
       └─ Jika ada perubahan -> buka / update PR: automation/pretio-daily-highlights

[GitHub Actions Mingguan — Senin 10:00 WITA]
  └─ python -m tooling.pretio_crawler.catalog_health
       └─ Cek HTTP status & expiry seluruh katalog di pretio/promos/catalog_app.json

[LLM Agent — On-Demand Saja]
  ├─ Tugas 1: Tambah katalog baru + buat adapter Python baru (1 negara / 1–3 toko per PR)
  ├─ Tugas 2: Perbaiki adapter yang error karena website toko ganti layout
  ├─ Tugas 3: Perbaiki link katalog 404 / expired dari laporan catalog_health
  └─ Tugas 4 (Opsional): Ekstraksi promo dari brosur JPG/PDF via Vision LLM
```

---

## 2. Daftar Workflow & Command Lokal

### GitHub Actions
| Workflow | Jadwal | Fungsi |
|---|---|---|
| `.github/workflows/pretio-daily-highlights.yml` | `09:17` & `21:17 WITA` + manual | Crawl semua adapter, hapus expired, update v1 + v2, buka/update PR harian |
| `.github/workflows/pretio-catalog-health.yml` | Senin `10:00 WITA` + manual | Cek link mati (404/5xx), bot-block (403), dan expired di `catalog_app.json` |
| `.github/workflows/pretio-content-skill-validation.yml` | Setiap PR / push `main` | Jalankan unit test crawler & validator + validasi ketat v1 & v2 |
| `.github/workflows/pretio-catalog.yml` | Setiap PR / push `main` | Playwright browser smoke test halaman publik katalog |

### Command Lokal (Dari Root Repo `maxqstudio.github.io`)
```bash
# 1. Uji coba crawl tanpa mengubah file (dry-run)
python -m tooling.pretio_crawler.runner --dry-run

# 2. Crawl 1 negara saja (misal Indonesia) dan tulis ke feed v1 + v2
python -m tooling.pretio_crawler.runner --countries ID

# 3. Crawl semua adapter + validasi ketat v1 & v2
python -m tooling.pretio_crawler.runner
python tooling/pretio_public_content/validate.py --strict-expiry
python -m tooling.pretio_crawler.runner --validate-v2-only

# 4. Cek kesehatan semua katalog di catalog_app.json
python -m tooling.pretio_crawler.catalog_health

# 5. Jalankan semua unit test
python -m unittest discover -s tooling/pretio_crawler -t . -p 'test_*.py' -v
python -m unittest discover -s tooling/pretio_public_content -p 'test_*.py' -v
```

---

## 3. Kontrak Teknis Pembuatan Adapter Baru

Untuk menambahkan 1 toko baru (misal `id_supermarketx.py`):

1. **Pastikan katalog terdaftar di `pretio/promos/catalog_app.json`:**
   - Tambahkan hostname resmi ke `allowed_hosts`.
   - Tambahkan entri aktif ke `items` (cek `id`, `url`, `logo_url`, `locations`).
   - Pastikan `source_url` produk dari adapter cocok dengan `official_match(source_host, catalog_host)` (subdomain dari domain katalog diperbolehkan, misal `shop.tiptop.co.id` cocok dengan `www.tiptop.co.id`).
2. **Buat file adapter di `tooling/pretio_crawler/adapters/<cc>_<retailer>.py`:**
   - Class dengan atribut: `name`, `country`, `catalog_id`, `retailer`, `max_items = 20`.
   - Method `fetch(self, root: Path, today: date) -> list[CrawledOffer]`.
   - Gunakan `canonical_country_location(root, cc)` untuk promo nasional, atau `canonical_province_locations(root, cc, [...])` untuk promo regional (kode harus persis sesuai `pretio/location/v2/<CC>.json`).
   - Hanya terima diskon asli toko (`promo_price < normal_price`, minimal diskon 5%, tolak `UVP`/MSRP, wajib punya `image_url` HTTPS produk individu, `valid_until` format `YYYY-MM-DD` dan belum kadaluarsa).
   - Gunakan Python stdlib saja (`urllib.request`, `json`, `re`) agar GitHub Actions cepat (~15–30 detik) tanpa install browser.
3. **Daftarkan di `tooling/pretio_crawler/adapters/__init__.py`:**
   - Tambahkan instance adapter ke list `ALL_ADAPTERS`.
4. **Tambah minimal 1 unit test offline di `tooling/pretio_crawler/test_crawler.py`** memakai sample JSON/HTML (tanpa hit jaringan saat unit test).
5. **Jalankan runner + semua validasi, buka PR, tunggu semua GitHub CI checks hijau, lalu squash-merge ke `main` jika semua gate lulus** (tahan hanya jika ada CI gagal atau anomali drop data >50%).

---

## 4. Prompt Siap Pakai untuk LLM Agent (Copy-Paste)

### Prompt 1 — Tambah Katalog Baru & Buat Adapter Otomatis (Fokus 1 Negara)
```text
Baca AGENTS.md dan tooling/pretio_crawler/PLAYBOOK.md terlebih dahulu.

Tugas: Tambahkan 2–3 katalog promo resmi baru untuk negara [ISI NEGARA, misal: Indonesia (ID) / Malaysia (MY) / Jerman (DE)] dan buatkan adapter Python otomatis untuk toko yang punya API/HTML harga promo terstruktur.

Aturan kerja:
1. Fokus HANYA di negara [ID]. Jangan ubah negara lain dan jangan membuat file audit massal.
2. Cari sumber resmi retailer (supermarket, minimarket, drugstore, atau online grocery resmi — BUKAN blog agregator).
3. Verifikasi setiap URL katalog (HTTP 200) lalu daftarkan ke pretio/promos/catalog_app.json (allowed_hosts + items dengan lokasi kanonik).
4. Untuk setiap toko yang punya JSON/GraphQL API atau HTML terstruktur dengan harga normal + harga promo + gambar produk individu, buat adapter baru di tooling/pretio_crawler/adapters/<cc>_<toko>.py, daftarkan di adapters/__init__.py, dan tambah unit test offline di test_crawler.py.
5. Gunakan canonical_country_location untuk promo nasional (masuk v1 + v2) atau canonical_province_locations untuk promo regional (masuk v2 saja, jangan bocor ke v1).
6. Jalankan seluruh unit test, jalankan `python -m tooling.pretio_crawler.runner --countries [ID]`, verifikasi `validate.py --strict-expiry` dan `--validate-v2-only` lulus 100%, buka 1 PR bersih ke main, tunggu semua GitHub CI checks hijau, lalu squash-merge ke main jika semua sesuai.
```

### Prompt 2 — Perbaiki Adapter yang Error di Laporan Harian
```text
Baca AGENTS.md dan tooling/pretio_crawler/PLAYBOOK.md terlebih dahulu.

Adapter `[NAMA_ADAPTER, misal: id_tiptop]` gagal di GitHub Actions dengan error:
`[PASTE PESAN ERROR / STATUS]`

Tugas:
1. Cek endpoint/HTML live toko tersebut dan cari penyebab error (perubahan URL, parameter API, atau selector HTML).
2. Perbaiki HANYA file adapter terkait di tooling/pretio_crawler/adapters/ dan perbarui unit test-nya di test_crawler.py.
3. Verifikasi dengan `python -m tooling.pretio_crawler.runner --countries [CC] --dry-run` serta seluruh unit test dan validator lulus 100%.
4. Buka PR kecil ke main, tunggu semua GitHub CI checks hijau, lalu squash-merge ke main jika semua sesuai.
```

### Prompt 3 — Bereskan Link Katalog 404 / Expired dari Health Check Mingguan
```text
Baca AGENTS.md terlebih dahulu.

Laporan `Pretio catalog promo health check` menemukan katalog bermasalah berikut di `pretio/promos/catalog_app.json`:
- `[catalog_id_1]` ([error / 404 / expired])
- `[catalog_id_2]` ([error / 404 / expired])

Tugas:
1. Cek langsung situs resmi masing-masing retailer untuk menemukan URL katalog promo resmi yang aktif (HTTP 200).
2. Perbarui `pretio/promos/catalog_app.json` (tambahkan `valid_until` jika URL bersifat periodik, atau hapus entri jika program katalognya benar-benar ditutup).
3. Jalankan `validate.py --baseline-catalog`, seluruh unit test, dan `catalog_health.py` untuk memastikan katalog yang diperbaiki sudah `ok`.
4. Buka PR kecil ke main, tunggu semua GitHub CI checks hijau, lalu squash-merge ke main jika semua sesuai.
```

### Prompt 4 — (Opsional) Tambah Negara Baru ke Feed v2
```text
Baca AGENTS.md dan tooling/pretio_crawler/PLAYBOOK.md terlebih dahulu.

Tugas: Aktifkan feed location-aware v2 untuk negara `[CC, misal: US / CL / RS / CH / ZA]` dengan membuat minimal 1–2 adapter resmi dari katalog yang sudah terdaftar di `pretio/promos/catalog_app.json`.

Aturan:
1. Jangan menyalin item legacy v1 secara membabi buta tanpa lokasi terverifikasi.
2. Buat adapter Python stdlib di `tooling/pretio_crawler/adapters/`, daftarkan di `ALL_ADAPTERS`, dan tambahkan unit test offline.
3. Pastikan `python -m tooling.pretio_crawler.runner --countries [CC]` menghasilkan `pretio/promos/highlights/v2/[CC].json` yang lulus `--validate-v2-only` dan `validate.py --strict-expiry`.
4. Buka PR ke main, tunggu semua GitHub CI checks hijau, lalu squash-merge ke main jika semua sesuai.
```

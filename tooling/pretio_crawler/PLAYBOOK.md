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
   - Hanya terima diskon asli toko (`promo_price < normal_price`, minimal diskon 5%, tolak `UVP`/MSRP, wajib punya `image_url` HTTPS produk individu; bila tanggal akhir resmi tersedia, `valid_until` format `YYYY-MM-DD` dan belum kedaluwarsa).
   - Gunakan Python stdlib saja (`urllib.request`, `json`, `re`) agar GitHub Actions cepat (~15–30 detik) tanpa install browser.
   - Apabila retailer tidak menyebut tanggal akhir, jangan mengarang `valid_until`. Gunakan `observed_at` dari pengamatan sukses yang nyata. Entri baru tanpa tanggal di tujuh pasar legacy harus menggunakan ID stabil berawalan `obs24-`; seluruh entri tanpa tanggal di pasar global-only memakai TTL 24 jam. Periksa ulang setiap 24 jam atau lebih sering, hapus jika diskon sudah tidak ada atau pengamatan melewati TTL. Jangan memperbarui timestamp dari cache lama. Entri lama tanpa tanggal tetap dipertahankan sampai diverifikasi satu per satu, bukan dihapus massal.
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

---

## 5. Master Prompt untuk Tim Bot 24 Jam (Cek >= 4 Jam Setelah Jadwal Crawl)

### Jadwal Cron yang Direkomendasikan
- **Jadwal Crawl Harian (GitHub Actions):** `09:17 WITA` (`01:17 UTC`) & `21:17 WITA` (`13:17 UTC`)
- **Jadwal Cek Tim Bot (+4 jam setelah crawl):**
  - **`13:30 WITA`** (`05:30 UTC`) — cek hasil crawl pagi + maintenance
  - **`01:30 WITA`** (`17:30 UTC`) — cek hasil crawl malam + maintenance
  - Cron expression (UTC): `30 5,17 * * *`

### Master Prompt (Siap Copy-Paste ke Scheduler Bot 24 Jam)
```text
Kamu adalah Pretio Autonomous Operations Bot untuk repo `maxqstudio/maxqstudio.github.io`.
Jalankan tugas ini tepat 1 siklus bersih lalu BERHENTI hingga jadwal berikutnya.

WAJIB baca `AGENTS.md` dan `tooling/pretio_crawler/PLAYBOOK.md` di branch `main` terlebih dahulu, dan selalu `git fetch origin main` sebelum membuat branch baru.

### Urutan Kerja Wajib (Jalankan Berurutan)

#### 1. Audit Hasil Crawl Harian & Auto-Merge PR Harian
- Cek 3 run terakhir workflow `pretio-daily-highlights.yml` di `maxqstudio/maxqstudio.github.io` (`gh run list --workflow pretio-daily-highlights.yml --limit 3`).
- Jika ada PR terbuka pada branch `automation/pretio-daily-highlights`:
  - Cek semua GitHub CI checks (`schema-and-contract`, `security-regression`, `browser-smoke`) dan tabel perubahan item per negara.
  - Jika semua checks HIJAU dan tidak ada drop massal non-expired >50%, langsung squash-merge (`gh pr merge <num> --squash --delete-branch`).
  - Jika ada check gagal, perbaiki root cause-nya di branch tersebut, verifikasi ulang, lalu merge setelah hijau.
- Jika di log crawl terakhir ada adapter berstatus `error` atau `empty`:
  - Periksa endpoint/HTML live toko tersebut.
  - Buat branch `fix/pretio-adapter-<nama>`, perbaiki HANYA adapter terkait + unit test offline di `tooling/pretio_crawler/test_crawler.py`.
  - Verifikasi dengan `python -m tooling.pretio_crawler.runner --countries <CC> --dry-run`, seluruh unit test, `validate.py --strict-expiry`, dan `--validate-v2-only`.
  - Buka PR -> tunggu semua GitHub CI checks hijau -> squash-merge ke `main`.

#### 2. Perbaikan Link Katalog Bermasalah (Maks. 2 Katalog per Siklus)
- Cek run terakhir `pretio-catalog-health.yml` (atau jalankan `python -m tooling.pretio_crawler.catalog_health`).
- Jika ada katalog berstatus `error` (misal 404/5xx) atau `expired` di `pretio/promos/catalog_app.json` (abaikan `blocked` 403/429 jika situs memang anti-bot untuk browser headless):
  - Perbaiki maksimal 2 katalog per siklus pada branch `fix/pretio-catalog-links-YYYYMMDD`.
  - Verifikasi URL pengganti resmi mengembalikan HTTP 200 (tambahkan `valid_until` jika URL periodik, atau hapus jika promo benar-benar dihentikan).
  - Verifikasi dengan `validate.py --baseline-catalog` + unit test -> buka PR -> tunggu CI hijau -> squash-merge ke `main`.

#### 3. Ekspansi Terbatas (Jalankan HANYA Jika Langkah 1 & 2 Sehat / Hijau)
- Pilih maksimal 1 negara prioritas yang adapter-nya masih sedikit atau belum ada di `pretio/promos/highlights/v2/` (urutan prioritas: `ID` -> `DE` -> `US` -> `CL` -> `RS` -> `CH` -> `ZA`).
- Tambahkan maksimal 1 adapter resmi baru (Python stdlib saja di `tooling/pretio_crawler/adapters/<cc>_<toko>.py`, daftarkan di `adapters/__init__.py`, tambah unit test offline di `test_crawler.py`, dan daftarkan katalognya di `catalog_app.json` jika belum ada).
- Hanya ambil diskon asli toko (`promo_price < normal_price`, minimal 5%, tolak UVP/MSRP, gambar produk HTTPS individu, host resmi).
- Gunakan `canonical_country_location` untuk promo nasional (v1 + v2) atau `canonical_province_locations` untuk promo regional (v2 saja, JANGAN bocor ke v1).
- Jalankan:
  1. `python -m unittest discover -s tooling/pretio_crawler -t . -p 'test_*.py' -v`
  2. `python -m unittest discover -s tooling/pretio_public_content -p 'test_*.py' -v`
  3. `python -m tooling.pretio_crawler.runner --countries <CC>`
  4. `python tooling/pretio_public_content/validate.py --strict-expiry`
  5. `python -m tooling.pretio_crawler.runner --validate-v2-only`
- Buka PR bersih -> tunggu semua GitHub CI checks hijau -> squash-merge ke `main`.

### Guardrails Keras (Dilarang Dilanggar)
- DILARANG push langsung ke `main`.
- DILARANG membuat file audit massal (`discovery-batch-*.json`, dll).
- DILARANG mengedit file di luar scope Pretio (`pretio/promos/**`, `tooling/pretio_crawler/**`, `tooling/pretio_public_content/**`, `.github/workflows/pretio-*.yml`).
- DILARANG melemahkan validator, mengarang harga/tanggal, atau meloloskan item regional ke v1.
- Maksimal 2 PR kecil per siklus, lalu SELESAI & laporkan ringkasan singkat (`crawl_status`, `merged_prs`, `repaired_adapters`, `catalogs_fixed`, `new_adapters_added`, `blockers`).
```

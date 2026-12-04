# TrackWise (Flask)

Website TrackWise + katalog produk (Shop) + login/logout + panel admin.
Semua halaman yang sebelumnya HTML biasa sekarang dilayani oleh Flask.

## Cara menjalankan (Windows)

1. Pasang Python 3.10 atau lebih baru dari python.org (centang "Add Python to PATH").
2. Buka folder ini di VS Code, lalu buka Terminal (menu Terminal > New Terminal).
3. Buat lingkungan Python dan pasang Flask:

       python -m venv venv
       venv\Scripts\activate
       pip install -r requirements.txt

4. Buat akun admin (hanya sekali):

       flask --app app create-admin

   Isi nama, email, dan password (minimal 8 karakter).
5. Jalankan:

       python app.py

6. Buka http://127.0.0.1:5000 di browser.

Untuk mengetes dari HP di Wi-Fi yang sama: jalankan `flask --app app run --host 0.0.0.0`, lalu buka `http://IP-LAPTOP:5000`.

## Struktur folder

    app.py              <- semua logika (halaman, login, produk, admin)
    templates/          <- halaman HTML (Jinja). base.html = header & footer bersama
    templates/admin/    <- halaman admin
    static/             <- CSS
    instance/           <- database (trackwise.db) dan kunci rahasia, JANGAN dibagikan

## Yang bisa dilakukan

- /shop        katalog: cari, filter kategori, urutkan harga
- /product/ID  detail produk + tombol pesan via WhatsApp
- /register, /login, logout lewat tombol di menu
- /admin       dashboard (jumlah produk dan pengguna), tambah/edit/hapus/sembunyikan produk, unggah gambar (gambar disimpan di database)
- /price       harga diambil dari database, jadi mengubah harga di Admin langsung mengubah halaman Price

## Mengubah harga

Login sebagai admin, buka Admin, klik Edit pada produk, ubah angkanya, Simpan.

## Sebelum dipasang online

- Jangan pakai `debug=True`. Jalankan dengan `FLASK_DEBUG=0` dan server produksi (misalnya gunicorn).
- Pasang HTTPS lalu set `COOKIE_SECURE=1`.
- Set `SECRET_KEY` lewat environment variable.
- Backup file `instance/trackwise.db` secara rutin.

## Online gratis tanpa masa aktif: Render + Neon

Web (Flask) jalan di **Render** (gratis), datanya di **Neon** (Postgres gratis). Alasannya: server gratis Render
menghapus file lokal setiap restart, jadi SQLite tidak aman di sana. Neon menyimpan data secara permanen.

Variabel yang diisi di Render (Environment):

| Nama | Isi |
|---|---|
| DATABASE_URL | alamat koneksi dari Neon (postgresql://...) |
| SECRET_KEY | teks acak panjang: `python -c "import secrets;print(secrets.token_hex(32))"` |
| COOKIE_SECURE | 1 |
| TRUST_PROXY | 1 |

Build Command: `pip install -r requirements.txt`
Start Command: `gunicorn app:app`

Membuat admin untuk database online (dari laptop, Windows CMD):

    set DATABASE_URL=postgresql://...isi dari Neon...
    flask --app app create-admin

(Render gratis tidak punya akses shell, jadi admin dibuat dari laptop ke database Neon.)

Catatan: web gratis Render tidur setelah 15 menit sepi; kunjungan pertama setelahnya butuh sekitar 1 menit.
Jangan pernah memasukkan DATABASE_URL atau SECRET_KEY ke dalam file kode atau GitHub.

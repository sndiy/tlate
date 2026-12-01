# Panduan Gaya Bahasa Indonesia (`id`)

> **Status:** `draft` (menunggu peninjauan pemilik repositori).

Panduan praktis konvensi gaya bahasa Indonesia yang digunakan bersama `glossary.md` saat menerjemahkan ke bahasa Indonesia (`--to id`).

## 1. Keputusan Tingkat Proyek (Ditetapkan Sekali di Glosarium)
- **Kata sapaan orang kedua (register):** pilih `Anda` (formal: dokumentasi resmi, laporan, kontrak, teks hukum) atau `kamu` (informal: buku populer, tutorial, gim). Jangan pernah mencampur keduanya dalam satu dokumen.
- **Register:** bahasa Indonesia baku (mengikuti **PUEBI** — *Pedoman Umum Ejaan Bahasa Indonesia* — dan **KBBI** — *Kamus Besar Bahasa Indonesia*) yang mengalir alami sekaligus selaras dengan nada dokumen sumber (humoris, instruksional, hukum, atau akademis).
- **Istilah teknis asing:** pertahankan istilah domain yang sudah mapan jika lazim dalam pemakaian bahasa Indonesia, atau gunakan padanan bahasa Indonesia yang disepakati secara konsisten di `glossary.md`. Miringkan (*italic*) pada kemunculan pertama bila perlu (misalnya *playtesting*, *framework*).
- **Nama fitur/produk/bagian:** terjemahkan atau pertahankan secara konsisten; sertakan istilah sumber dalam tanda kurung pada kemunculan pertama bila membantu pembaca.

## 2. Ejaan Baku dan Tata Bahasa Inti
- Gunakan ejaan baku KBBI: *desainer, analisis, aktivitas, teknologi, risiko, kualitas, ubah* (bukan *rubah*), *praktik, nasihat* (hindari bentuk tidak baku seperti *analisa, aktifitas, resiko, praktek*).
- Bedakan awalan pasif `di-` (ditulis serangkai: *dibuat*, *disimpan*) dengan kata depan penunjuk tempat `di` (ditulis terpisah: *di sini*, *di folder*). Demikian pula pisahkan `ke` dan `dari` untuk kata depan arah/tempat.
- Hindari terjemahan kaku kata demi kata / kalke pasif (*"dilakukan oleh…"*, *"adalah merupakan…"*). Terjemahkan **makna**, bukan meniru struktur kalimat bahasa sumber secara harfiah, dan pecah kalimat sumber yang terlalu panjang menjadi klausa bahasa Indonesia yang alami tanpa menghilangkan makna.
- Terjemahkan kutipan secara alami sambil menjaga nama pembicara dan sitasi tetap utuh.
- Pertahankan elemen yang tidak boleh diterjemahkan: kode, nama variabel, URL, surel, placeholder (`{name}`, `%s`, `⟦P1⟧`), rumus, serta nama diri/merek/judul karya.

## 3. Angka, Tanggal, Mata Uang, dan Satuan
- Pemisah ribuan menggunakan titik `.` dan pemisah desimal menggunakan koma `,`: `1.250,50` pada teks berjalan (jangan ubah angka di dalam kode, rumus, atau tabel data mentah kecuali diminta).
- Tanggal: `26 November 2026` (hari bulan tahun).
- Mata uang: `Rp1.000.000` (tanpa spasi setelah `Rp`); mata uang asing mengikuti konvensi sumber (`US$79,99`).
- Persentase: `15%` atau `15 persen` dalam teks berjalan; pertahankan satuan SI (`km`, `kg`).

## 4. Jebakan Terjemahan / False Friends Umum (EN → ID)

| Bahasa Inggris | Hindari (kalke) | Padanan yang tepat konteks |
|---|---|---|
| `actually` | aktualnya | sebenarnya |
| `eventually` | eventual | akhirnya |
| `sensible` | sensibel | masuk akal, bijak |
| `library` (pemrograman) | libreri | pustaka / *library* |
| `interest` (desain/psikologi) | bunga | minat, ketertarikan (*bunga* hanya untuk keuangan) |
| `judgment` | penghakiman | penilaian (*penghakiman* hanya untuk konteks hukum/keagamaan) |
| `rant` | kata-kata kasar | omelan, uraian panjang |
| `pretend` | pretensi | berpura-pura |

> Daftar di atas hanyalah contoh. Catat entri khusus proyek di bawah **Forbidden translations** pada `glossary.md` dan pilih makna yang sesuai dengan domain dokumen.

## 5. Konsistensi, Tipografi, dan Subtitel
- **Satu istilah = satu padanan.** Jika suatu istilah berubah di tengah proyek, perbarui di seluruh dokumen.
- Sinkronkan judul bagian dan rujukan silang internal (*"lihat Bab 5"*).
- Akronim: jabarkan pada kemunculan pertama bila belum dikenal luas dalam bahasa Indonesia.
- Batas subtitel bawaan: maksimal `2` baris per cue, `42` karakter/baris, dan `17` karakter/detik (`CPS`).

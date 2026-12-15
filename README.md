# LLM-TestQuality

LLM destekli kod kalitesi analizi, birim testi üretimi ve **test kalitesi ölçümü** yapan bir
komut satırı aracı. Claude (varsayılan: `claude-opus-5-5`) ile çalışır; LLM'in yorumunu her
zaman ölçülebilir sinyallerle (ruff, karmaşıklık, coverage, mutasyon testi) birleştirir.

## Ne yapar?

| Komut | Ne ölçer / üretir |
|---|---|
| `tq analyze <yol>` | Ruff bulguları + fonksiyon bazında döngüsel karmaşıklık + Claude kod incelemesi → 0-100 kalite puanı |
| `tq generate <modül.py>` | pytest testleri üretir, **çalıştırır**, başarısız testleri ve kapsanmayan satırları modele geri besleyip hedef kapsama ulaşana kadar iyileştirir |
| `tq evaluate <modül.py> -t <test.py>` | Var olan testlerin kalitesi: satır kapsamı + **mutasyon skoru** + Claude değerlendirmesi |

Mutasyon testi, kaynak koda küçük hatalar (`<` → `<=`, `+` → `-`, `return x` → `return None` …)
ekleyip testlerin bunları yakalayıp yakalamadığına bakar. Kapsamı %100 olup tek bir
`assert` içermeyen bir test paketi bu sayede düşük puan alır.

## Kurulum

[uv](https://docs.astral.sh/uv/) ile:

```bash
uv tool install git+https://github.com/cemserdar/LLM-TestQuality
# veya geliştirme için
git clone https://github.com/cemserdar/LLM-TestQuality && cd LLM-TestQuality && uv sync
```

Claude API kimlik bilgisi:

```bash
ant auth login          # tarayıcıdan Claude Console oturumu (önerilen)
# veya
export ANTHROPIC_API_KEY=...
```

`--no-llm` ile çalışan komutlar (statik analiz, kapsam, mutasyon) API anahtarı gerektirmez.

## Kullanım

```bash
# Kod kalitesi (klasör veya dosya)
tq analyze src/
tq analyze src/ --no-llm --min-score 70        # CI kapısı: 70 altı → çıkış kodu 1
tq analyze src/ -f markdown -o kalite.md        # PR yorumu için rapor

# Test üretimi (en fazla 3 tur, hedef %90 kapsam)
tq generate src/paket/modul.py
tq generate src/paket/modul.py --rounds 5 --coverage 95 --out tests/test_modul.py

# Test kalitesi
tq evaluate src/paket/modul.py -t tests/test_modul.py
tq evaluate src/paket/modul.py -t tests/test_modul.py --mutants 50 --workers 8 -f json
```

### Puanlama

- **analyze:** statik puan (ruff yoğunluğu, ortalama/en yüksek karmaşıklık) %40 + Claude puanı %60.
- **evaluate:** kapsam %30 + mutasyon skoru %40 + Claude puanı %30. Testler geçmiyorsa puan 0.
  Bir bileşen yoksa (ör. `--no-llm`) ağırlıklar diğerlerine dağıtılır.

### Ayarlar

| Ortam değişkeni / seçenek | Varsayılan | Açıklama |
|---|---|---|
| `TQ_MODEL` / `--model` | `claude-opus-5-5` | Kullanılacak Claude modeli |
| `TQ_EFFORT` / `--effort` | `high` | `low` … `max`; düşük effort daha hızlı ve ucuzdur |
| `TQ_MAX_TOKENS` | `64000` | Yanıt başına üst sınır (akış/streaming ile istenir) |
| `TQ_FALLBACKS` | `1` | Model bir isteği reddederse sunucu tarafında yedek modele geçiş |

## Teknik notlar

- Python 3.12+, `uv`, Typer + Rich CLI, Pydantic v2.
- Claude çağrıları resmi `anthropic` SDK'sı ile yapılır: yapılandırılmış çıktı (Pydantic şeması),
  adaptive thinking, `effort` ayarı, streaming ve `server-side-fallback` beta'sı.
- Üretilen testler ayrı bir süreçte, `pytest-cov` ile çalıştırılır; mutasyon testi projenin
  geçici kopyalarında paralel yürütülür, kaynak dosyalarınız hiçbir zaman değiştirilmez.
- Testler gerçek API'yi çağırmaz (sahte LLM ile çalışır): `uv run pytest`.

## Geliştirme

```bash
uv sync
uv run ruff check src tests && uv run ruff format --check src tests
uv run mypy
uv run pytest
```

## Lisans

MIT

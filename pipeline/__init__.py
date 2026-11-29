"""Backend v2 della Control Tower: pipeline a passi separati.

1. raccolta (fonti ufficiali)   -> pipeline.sources / ingest (fase 2)
2. estrazione (Gemini)          -> extract (fase 2)
3. validazione                  -> pipeline.models
4. calcolo eventi -> giorni     -> pipeline.derive
5. pubblicazione                -> publish (fase 2)
"""

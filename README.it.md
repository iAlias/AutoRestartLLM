# AutoRestartLLM

**Un watchdog Windows portabile che tiene Claude Code in esecuzione oltre i rate limit, senza supervisione.**

[![Piattaforma](https://img.shields.io/badge/piattaforma-Windows-0078d6)](#requisiti)
[![Python](https://img.shields.io/badge/Python-3.9%2B-3776ab)](https://www.python.org/)
[![Build](https://img.shields.io/badge/build-PyInstaller-informational)](#compilare-leseguibile-portabile)
[![Licenza](https://img.shields.io/badge/licenza-MIT-green)](LICENSE)

🇬🇧 [Read in English](README.md)

**AutoRestartLLM** è uno strumento di automazione Windows portabile che tiene
[Claude Code](https://docs.anthropic.com/en/docs/claude-code) in esecuzione in
modo continuo — anche dopo un rate limit. Invia automaticamente un messaggio
di ripresa all'avvio di ogni sessione, monitora l'output alla ricerca di
segnali di rate limit, attende il tempo corretto (leggendo l'orario di reset
direttamente dal messaggio di Claude, quando disponibile) e riavvia la
sessione senza alcun intervento manuale.

---

## Indice

- [Funzionalità](#funzionalità)
- [Avvio rapido](#avvio-rapido)
- [Configurazione](#configurazione)
- [Compilare l'eseguibile portabile](#compilare-leseguibile-portabile)
- [Come funziona](#come-funziona)
- [Modalità di esecuzione](#modalità-di-esecuzione)
- [Log](#log)
- [Consigli Windows per la stabilità](#consigli-windows-per-la-stabilità)
- [Sviluppo](#sviluppo)
- [Requisiti](#requisiti)
- [Licenza](#licenza)

---

## Funzionalità

| Funzionalità | Dettagli |
|---|---|
| **Eseguibile .exe portabile** | Un solo file, nessuna installazione richiesta |
| **Uso per progetto** | Basta copiare lo strumento in qualsiasi cartella di progetto ed eseguirlo lì |
| **Riavvio automatico** | Rileva `rate limit`, `quota exceeded`, `you've hit your limit`, ecc. |
| **Attesa intelligente** | Legge l'orario esatto di reset dal messaggio di Claude; in mancanza usa un valore predefinito configurabile |
| **Iniezione di contesto** | Legge `context.txt` e lo aggiunge al messaggio di ripresa |
| **Due modalità di esecuzione** | *Modalità pipe* (predefinita, monitoraggio completo) e *modalità finestra* (nuova finestra CMD + pyautogui) |
| **Configurabile** | Tutte le impostazioni sono nel dizionario `CONFIG` in cima a `main.py` |
| **Log** | Tutto viene scritto in `claude_auto.log` nella cartella del progetto |

---

## Avvio rapido

### 1. Prerequisiti

- Windows 10 / 11
- Python 3.9+ (necessario solo se non si usa l'`.exe` precompilato)
- [Claude Code CLI](https://docs.anthropic.com/en/docs/claude-code) installato e disponibile nel `PATH`

### 2. Installare le dipendenze Python

```bash
pip install -r requirements.txt
```

### 3. Copiare lo strumento nella cartella del progetto

```
my-project/
├── main.py          ← AutoRestartLLM
├── context.txt      ← (opzionale) contesto extra inviato a Claude a ogni riavvio
└── ... i file del tuo progetto ...
```

### 4. (Opzionale) Creare `context.txt`

Se nella stessa cartella dello strumento è presente un file `context.txt`, il
suo contenuto viene aggiunto al messaggio di ripresa:

```
You are working on a Python REST API.
The main entry point is src/app.py.
Always write type hints and docstrings.
```

### 5. Eseguire

```bash
python main.py
```

Oppure fare doppio clic sull'`.exe`, se già compilato (vedi sotto).

---

## Configurazione

Apri `main.py` e modifica il dizionario `CONFIG` vicino all'inizio del file.
Tutte le opzioni sono documentate inline; le più importanti sono:

| Chiave | Predefinito | Descrizione |
|---|---|---|
| `claude_command` | `"claude"` | Nome/percorso dell'eseguibile della CLI Claude |
| `continue_message` | `"continua da dove ti eri fermato"` | Messaggio inviato a ogni avvio di sessione |
| `default_wait_hours` | `5` | Ore di attesa quando l'orario di reset non può essere ricavato |
| `claude_startup_delay_seconds` | `5` | Secondi di attesa prima di inviare il messaggio, per lasciare inizializzare Claude |
| `context_file` | `"context.txt"` | Nome del file di contesto opzionale |
| `log_file` | `"claude_auto.log"` | Nome del file di log |
| `rate_limit_patterns` | vedi file | Elenco di stringhe che fanno scattare un riavvio |
| `max_restarts` | `0` (illimitati) | Impostare un numero positivo per limitare i riavvii |
| `open_new_window` | `False` | `True` = nuova finestra CMD + digitazione via pyautogui |

---

## Compilare l'eseguibile portabile

### Installare PyInstaller

```bash
pip install pyinstaller
```

### Compilazione

```bash
pyinstaller --onefile main.py
```

L'eseguibile risultante si trova in:

```
dist/main.exe
```

Copia `dist/main.exe` nella cartella del progetto insieme a un eventuale
`context.txt`. Sulla macchina di destinazione non serve alcuna installazione
di Python.

> [!TIP]
> Aggiungi `--icon=youricon.ico` al comando `pyinstaller` per impostare
> un'icona personalizzata.

---

## Come funziona

```
┌─────────────────────────────────────────────────┐
│  AutoRestartLLM starts                          │
│  ↓                                              │
│  Load context.txt (if present)                  │
│  ↓                                              │
│  Launch:  claude                                │
│  Wait claude_startup_delay_seconds              │
│  Send:    "continua da dove ti eri fermato"     │
│           + context (if any)                    │
│  ↓                                              │
│  Monitor output line by line                    │
│  ┌──────────────────────────────────────────┐   │
│  │ rate limit detected?                     │   │
│  │  YES → parse reset time from message     │   │
│  │         (or use default_wait_hours)      │   │
│  │         stop session                     │   │
│  │         wait (with countdown)            │   │
│  │         restart ──────────────────────── ┘   │
│  │  NO  → session ended normally → exit    │   │
│  └──────────────────────────────────────────┘   │
└─────────────────────────────────────────────────┘
```

### Rilevamento del rate limit

AutoRestartLLM osserva ogni riga dell'output di Claude (codici ANSI rimossi)
alla ricerca di uno di questi pattern (senza distinzione tra maiuscole e
minuscole):

- `rate limit`
- `try again later`
- `quota exceeded`
- `you've hit your limit`
- `too many requests`

Quando un pattern viene individuato, lo strumento prova anche a leggere
l'orario preciso di reset da messaggi come:

```
You've hit your limit · resets 7:10pm (Europe/Rome)
```

Se l'orario viene trovato, lo strumento attende esattamente fino a
quell'orario (più un margine di sicurezza di 5 minuti). Altrimenti attende
`default_wait_hours`.

---

## Modalità di esecuzione

### Modalità pipe (predefinita, `open_new_window = False`)

Claude viene eseguito come processo figlio di AutoRestartLLM, con stdin/stdout
collegati tramite pipe. L'output viene mostrato in tempo reale nel terminale e
contemporaneamente analizzato alla ricerca di segnali di rate limit. L'input
viene inviato tramite la pipe — nessuna automazione GUI necessaria.

**Consigliata per la maggior parte degli utenti.**

### Modalità finestra (`open_new_window = True`)

Richiede `pyautogui` e `pygetwindow`.

AutoRestartLLM apre una *nuova* finestra CMD e digita il messaggio di ripresa
tramite simulazione da tastiera con `pyautogui`. Utile se Claude Code richiede
un TTY completo o se la sua TUI non funziona con l'I/O tramite pipe.

> [!WARNING]
> In modalità finestra il rilevamento del rate limit tramite il monitoraggio
> dell'output non è disponibile. Lo strumento attende semplicemente la fine
> del processo e non riavvia automaticamente in caso di rate limit.

---

## Log

Tutti gli eventi vengono scritti in `claude_auto.log`, nella cartella dello
strumento:

```
2025-01-15 09:00:00 [INFO    ] AutoRestartLLM v1.0
2025-01-15 09:00:00 [INFO    ] Working directory : C:\projects\my-app
2025-01-15 09:00:05 [INFO    ] Claude started (PID 12345)
2025-01-15 09:00:10 [INFO    ] → Sent: 'continua da dove ti eri fermato'
2025-01-15 12:34:56 [WARNING ] Rate-limit signal detected: 'you've hit your limit · resets 2:10pm (Europe/Rome)'
2025-01-15 12:34:56 [INFO    ] Parsed reset time: 2:10PM (Europe/Rome) → wait 1h 35m
2025-01-15 14:10:00 [INFO    ] Restart #1
```

---

## Consigli Windows per la stabilità

1. **Aggiungi Claude al `PATH`** — apri *Proprietà del sistema → Variabili
   d'ambiente* e assicurati che la cartella contenente `claude.exe` sia
   elencata.
2. **Esegui come Amministratore** se il focus della finestra
   (`pygetwindow.activate()`) non funziona.
3. **Disattiva il risparmio energetico** — imposta il piano energetico su
   *Prestazioni elevate* per evitare che il PC vada in sospensione durante le
   attese lunghe.
4. **Esclusione antivirus** — aggiungi la cartella dello strumento alla lista
   di esclusioni dell'antivirus per evitare falsi positivi sull'`.exe` o sugli
   hook da tastiera di `pyautogui`.
5. **Failsafe di pyautogui** — sposta rapidamente il mouse nell'angolo in alto
   a sinistra dello schermo per interrompere pyautogui in un'emergenza.

---

## Sviluppo

### Eseguire i test

```bash
pip install pytest
python -m pytest tests/ -v
```

### Struttura del progetto

```
AutoRestartLLM/
├── main.py              # Script principale di automazione
├── requirements.txt     # Dipendenze Python
├── tests/
│   └── test_main.py     # Test unitari
├── .gitignore
└── README.md
```

---

## Requisiti

- Windows 10 / 11
- Python 3.9+ (necessario solo se non si usa l'`.exe` precompilato)
- [Claude Code CLI](https://docs.anthropic.com/en/docs/claude-code) installato e disponibile nel `PATH`
- Opzionale, per la *modalità finestra*: `pyautogui`, `pygetwindow`, `pywin32` (installati automaticamente su Windows tramite `requirements.txt`)

---

## Licenza

[MIT](LICENSE) © 2026 iAlias

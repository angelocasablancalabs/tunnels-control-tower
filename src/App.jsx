import { useState, useEffect } from 'react';
import { 
  MountainSnow, 
  AlertTriangle, 
  Clock, 
  ExternalLink, 
  Calendar,
  Search,
  RefreshCw,
  Info
} from 'lucide-react';

const formatDateIT = (isoDate) => {
  if (!isoDate) return '';
  const parts = isoDate.split('-');
  if (parts.length === 3) return `${parts[2]}/${parts[1]}/${parts[0]}`;
  return isoDate;
};

const MONTHS_IT = [
  'gennaio', 'febbraio', 'marzo', 'aprile', 'maggio', 'giugno',
  'luglio', 'agosto', 'settembre', 'ottobre', 'novembre', 'dicembre'
];

// Orari (Europe/Rome) dei giri pianificati su cron-job.org: tenerli allineati al job.
// Ogni giro ricontrolla le fonti; Gemini viene chiamato solo se una fonte è cambiata.
const UPDATE_SLOTS = [
  '07:15', '08:15', '09:15', '10:15', '11:15', '12:15', '13:15',
  '14:15', '15:15', '16:15', '17:15', '18:15', '19:15'
];

// Prossimo giro rispetto all'ora attuale di Roma: "16:15" oppure "domani 07:15".
const getNextUpdateLabel = (now = new Date()) => {
  const romeTime = now.toLocaleTimeString('it-IT', {
    timeZone: 'Europe/Rome', hour: '2-digit', minute: '2-digit', hour12: false
  });
  const next = UPDATE_SLOTS.find((slot) => slot > romeTime);
  return next || `domani ${UPDATE_SLOTS[0]}`;
};

// Normalizzatore stringhe: rimuove trattini strani, accenti e spazi multipli
const norm = (str) => (str || '')
  .toLowerCase()
  .replace(/[\u2010-\u2015\u2212]/g, '-')
  .replace(/\s+/g, ' ');

// Risoluzione deterministica della fonte ufficiale: nessun URL generato dal modello,
// solo una mappa corridoio + parole chiave verso il portale del gestore competente.
const getCorridorOfficialSource = (corridorKey, corridorData) => {
  if (!corridorData) return null;
  const hasContent = Boolean(
    corridorData.title ||
    corridorData.details ||
    corridorData.micro_stops ||
    corridorData.status === 'BLOCCO_TOTALE'
  );
  if (!hasContent) return null;

  const text = norm(`${corridorData.title} ${corridorData.details}`);

  if (corridorKey === 'frejus') {
    if (text.includes('aprr')) {
      return { name: 'APRR', url: 'https://www.aprr.fr/' };
    }
    if (text.includes('a32') || text.includes('sitaf') || text.includes('susa') || text.includes('oulx') || text.includes('bussoleno')) {
      return { name: 'SITAF', url: 'https://www.sitaf.it/' };
    }
    return { name: 'SFTRF', url: 'https://www.sftrf.fr/it/autoroute/travaux-et-fermetures/' };
  }

  if (corridorKey === 'monte_bianco') {
    if (text.includes('a40') || text.includes('atmb') || text.includes('vuache') || text.includes('egratz') || text.includes('chavants')) {
      return { name: 'ATMB', url: 'https://www.atmb.com/' };
    }
    if (/\brav/.test(text)) {
      return { name: 'RAV S.p.A.', url: 'https://www.ravspa.it/' };
    }
    if (text.includes('a5') || text.includes('sav') || text.includes('arnad')) {
      return { name: 'SAV A5', url: 'https://www.sav-a5.it/' };
    }
    return { name: 'TMB-GEIE', url: 'https://www.tunnelmb.net/it-IT/interruzioni-e-previsioni' };
  }

  return null;
};

// Binari per senso di marcia: le fasce arrivano già calcolate dalla pipeline v2
// (segments in minuti dalla mezzanotte, una per senso). Nessuna inferenza dal testo.
const RAIL_DIRECTIONS = [
  { key: 'IT_FR', arrow: '↑', label: 'IT→FR', name: 'Italia → Francia' },
  { key: 'FR_IT', arrow: '↓', label: 'FR→IT', name: 'Francia → Italia' },
];

// layer: ordine di disegno (gialli sotto, rosso sopra, stop tecnici in cima).
const SEGMENT_STYLES = {
  restricted: { layer: 1, className: 'bg-ocra-300', title: 'Restrizione: il 40-44t passa' },
  unverified: { layer: 1, className: 'bg-ocra-300 rail-hatch', title: 'Deviazione da verificare per i 40-44t' },
  closed: { layer: 2, className: 'bg-rose-300', title: 'Blocco: nessun transito per i 40-44t' },
  micro: { layer: 3, className: 'bg-yellow-300', title: 'Stop tecnico' },
};

const MINUTES_PER_DAY = 1440;

const formatMinutes = (min) =>
  `${String(Math.floor(min / 60)).padStart(2, '0')}:${String(min % 60).padStart(2, '0')}`;

// Fasce di un binario. Difensivo sui dati generati: fasce senza direction (snapshot
// precedenti allo schema 3) valgono per entrambi i binari; fasce malformate si scartano.
const getRailSegments = (corridorData, direction) => {
  const segments = Array.isArray(corridorData?.segments) ? corridorData.segments : [];
  return segments
    .filter((seg) => SEGMENT_STYLES[seg?.type] && (!seg.direction || seg.direction === direction))
    .filter((seg) => Number.isFinite(seg.start_min) && Number.isFinite(seg.end_min) && seg.end_min > seg.start_min)
    .sort((a, b) => SEGMENT_STYLES[a.type].layer - SEGMENT_STYLES[b.type].layer);
};

// Badge di stato: management by exception — si segnala solo il blocco totale.
const StatusBadge = ({ status }) => {
  if (status !== 'BLOCCO_TOTALE') return null;
  return (
    <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded text-xs font-bold bg-rose-50 text-rose-700 border border-rose-200 shrink-0">
      <span className="w-2 h-2 rounded-full bg-rose-600 animate-pulse"></span>
      BLOCCO TOTALE
    </span>
  );
};

// Contenuto di una cella corridoio, condiviso tra tabella desktop e card mobile:
// - BLOCCO_TOTALE: badge rosso + titolo in grassetto + dettagli + micro-stop.
// - Eventi senza blocco: nessun badge, testo uniforme in peso regolare + micro-stop.
// - Giornata regolare o priva di eventi: cella completamente vuota.
const CorridorContent = ({ corridor, corridorKey }) => {
  if (!corridor) return null;

  const isBlock = corridor.status === 'BLOCCO_TOTALE';
  const title = (corridor.title || '').trim();
  const details = (corridor.details || '').trim();
  // La pipeline v2 unisce gli eventi del giorno con " · ": una riga per evento.
  const detailLines = details.split(' · ').map((line) => line.trim()).filter(Boolean);
  const microStops = (corridor.micro_stops || '').trim();
  const source = getCorridorOfficialSource(corridorKey, corridor);

  if (!isBlock) {
    if (corridor.status === 'REGOLARE') return null;
    if (!title && !details && !microStops) return null;
    return (
      <>
        {title && (
          <p className="font-normal text-slate-700 leading-relaxed text-xs">{title}</p>
        )}
        {detailLines.length > 0 && (
          <div className="mt-1 space-y-1">
            {detailLines.map((line, idx) => (
              <p key={idx} className="font-normal text-slate-700 leading-relaxed text-xs">{line}</p>
            ))}
          </div>
        )}
        {microStops && (
          <div className="text-[11px] font-medium text-slate-600 bg-slate-100 px-2 py-0.5 rounded inline-block mt-1">
            ⏱️ {microStops}
          </div>
        )}
        {source && (
          <div className="mt-1.5 flex items-center">
            <a
              href={source.url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 text-[11px] font-medium text-slate-400 hover:text-blue-600 transition-colors"
              title={`Apri portale ufficiale ${source.name}`}
            >
              <span>{source.name}</span>
              <ExternalLink className="w-3 h-3" />
            </a>
          </div>
        )}
      </>
    );
  }

  return (
    <>
      {/* Badge sempre sopra il titolo: il titolo usa tutta la larghezza della cella */}
      <div className="flex flex-col items-start gap-1.5 mb-1.5">
        <StatusBadge status={corridor.status} />
        {title && <span className="font-bold text-slate-900 leading-snug text-sm md:text-xs">{title}</span>}
      </div>
      {detailLines.length > 0 && (
        <div className="space-y-1 mb-1">
          {detailLines.map((line, idx) => (
            <p key={idx} className="text-slate-600 leading-relaxed text-xs">{line}</p>
          ))}
        </div>
      )}
      {microStops && (
        <div className="text-[11px] font-medium text-slate-600 bg-slate-100 px-2 py-0.5 rounded inline-block mt-0.5">
          ⏱️ {microStops}
        </div>
      )}
      {source && (
        <div className="mt-1.5 flex items-center">
          <a
            href={source.url}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 text-[11px] font-medium text-slate-400 hover:text-blue-600 transition-colors"
            title={`Apri portale ufficiale ${source.name}`}
          >
            <span>{source.name}</span>
            <ExternalLink className="w-3 h-3" />
          </a>
        </div>
      )}
    </>
  );
};

// Etichette dei due binari, una sola volta nell'intestazione fissa (desktop): così il
// binario resta continuo da un giorno all'altro. Larghezza uguale al binario (w-16).
const RailDirectionLabels = () => (
  <div className="flex w-16 shrink-0 self-stretch border-r border-slate-400 normal-case tracking-tight">
    {RAIL_DIRECTIONS.map(({ key, arrow, label, name }, idx) => (
      <div
        key={key}
        className={`flex-1 flex flex-col items-center justify-center leading-none gap-0.5 ${idx > 0 ? 'border-l border-white' : ''}`}
        title={`Binario direzione ${name}`}
      >
        <span className="text-sm font-extrabold text-white">{arrow}</span>
        <span className="text-[9px] font-bold text-slate-300">{label}</span>
      </div>
    ))}
  </div>
);

// Altezza reale dell'intestazione fissa (sugli schermi stretti va a capo): la riga di
// intestazione della tabella si ferma subito sotto (--header-h) invece di finirci nascosta.
// Callback ref di React 19: la funzione restituita viene chiamata allo smontaggio.
const trackHeaderHeight = (node) => {
  if (!node) return undefined;
  const root = document.documentElement;
  const update = () => root.style.setProperty('--header-h', `${node.offsetHeight}px`);
  update();
  const observer = new ResizeObserver(update);
  observer.observe(node);
  return () => observer.disconnect();
};

// COMPONENTE: Binario orario doppio, un nastro per senso di marcia. Layout fisso
// (cambiano solo i colori): a sinistra IT→FR (↑), a destra FR→IT (↓); 00h in alto.
const TimelineRibbon = ({ day, corridorKey }) => {
  const corridorData = day?.[corridorKey];
  // Senza fasce orarie (snapshot non v2) il binario non può dire "aperto": resta grigio.
  const hasTimeline = Array.isArray(corridorData?.segments);
  const railBg = hasTimeline ? 'bg-emerald-200' : 'bg-slate-200';

  return (
    <div className="flex flex-col w-14 sm:w-16 self-stretch border-r border-slate-200 md:border-slate-400 shrink-0 select-none">
      <div className="relative flex-1 flex gap-px bg-white">
        {RAIL_DIRECTIONS.map(({ key, name }) => (
          <div
            key={key}
            className={`relative flex-1 ${railBg} overflow-hidden`}
            title={hasTimeline ? undefined : 'Fasce orarie non disponibili'}
          >
            {getRailSegments(corridorData, key).map((seg, idx) => {
              const style = SEGMENT_STYLES[seg.type];
              const topPct = (seg.start_min / MINUTES_PER_DAY) * 100;
              const heightPct = ((seg.end_min - seg.start_min) / MINUTES_PER_DAY) * 100;
              return (
                <div
                  key={idx}
                  className={`absolute inset-x-0 ${style.className}`}
                  style={{ top: `${topPct}%`, height: `${heightPct}%`, minHeight: '4px' }}
                  title={`${style.title} · ${name} · ${formatMinutes(seg.start_min)}-${formatMinutes(seg.end_min)}`}
                />
              );
            })}
          </div>
        ))}

        {/* Tacche orarie su entrambi i binari, etichetta al centro */}
        {[
          { pct: 25, label: '06h' },
          { pct: 50, label: '12h' },
          { pct: 75, label: '18h' },
        ].map(({ pct, label }) => (
          <div
            key={label}
            className="absolute left-0 right-0 flex items-center pointer-events-none -translate-y-1/2"
            style={{ top: `${pct}%` }}
          >
            <div className="flex-1 border-t border-slate-500/30" />
            <span className="text-[8px] font-semibold text-slate-600 bg-white/75 rounded-sm px-0.5 leading-none">
              {label}
            </span>
            <div className="flex-1 border-t border-slate-500/30" />
          </div>
        ))}
      </div>
    </div>
  );
};

export default function App() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [filterAxis, setFilterAxis] = useState('ALL');
  const [searchTerm, setSearchTerm] = useState('');

  useEffect(() => {
    // Sorgente dati: snapshot della pipeline v2 (fasce orarie per senso di marcia).
    // VITE_DATA_FILE resta come override per prove locali.
    const dataUrl = import.meta.env.VITE_DATA_FILE || 'traffic_data.json';
    fetch(`./${dataUrl}`)
      .then((res) => {
        if (!res.ok) throw new Error('Dati non trovati');
        return res.json();
      })
      .then((json) => {
        setData(json);
        setLoading(false);
      })
      .catch((err) => {
        console.error('Errore caricamento dati:', err);
        setLoading(false);
      });
  }, []);

  if (loading) {
    return (
      <div className="min-h-screen flex flex-col items-center justify-center bg-slate-900 text-white font-sans">
        <RefreshCw className="w-10 h-10 animate-spin text-blue-500 mb-4" />
        <p className="text-lg font-semibold tracking-wide">Caricamento Control Tower...</p>
      </div>
    );
  }

  if (!data || !data.days) {
    return (
      <div className="min-h-screen flex flex-col items-center justify-center bg-slate-900 text-white p-6 font-sans">
        <AlertTriangle className="w-12 h-12 text-amber-500 mb-4" />
        <h2 className="text-xl font-bold mb-2">Dati non disponibili</h2>
        <p className="text-slate-400 text-center max-w-md">
          Esegui <code className="text-blue-400 bg-slate-800 px-2 py-1 rounded">python -m pipeline</code> per raccogliere i dati.
        </p>
      </div>
    );
  }

  // "Oggi" calcolato lato browser in fuso orario di Roma: il JSON è un artefatto
  // statico generato offline, quindi day.is_today può essere obsoleto dopo la mezzanotte.
  const todayRome = new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Rome' }).format(new Date());

  const filteredDays = data.days.filter((day) => {
    // Finestra mobile: si scartano i giorni passati (le date mancanti restano visibili).
    if (day.date && day.date < todayRome) return false;
    if (!searchTerm.trim()) return true;
    const term = searchTerm.trim().toLowerCase();
    const termWithSlash = term.replace(/[.\- ]/g, '/');
    // 1. Corridor text match (con guardie difensive sui dati generati dal modello)
    const frejusText = `${day.frejus?.title || ''} ${day.frejus?.details || ''} ${day.frejus?.micro_stops || ''}`.toLowerCase();
    const mbText = `${day.monte_bianco?.title || ''} ${day.monte_bianco?.details || ''} ${day.monte_bianco?.micro_stops || ''}`.toLowerCase();
    const matchCorridor = frejusText.includes(term) || mbText.includes(term);
    // 2. Corrispondenza data in formato ISO, italiano (21/10/2026) e naturale (21 ottobre)
    const dateIT = formatDateIT(day.date);
    const dateITWithSlash = dateIT.replace(/[.\- ]/g, '/');
    const parts = (day.date || '').split('-');
    let naturalDateIT = '';
    if (parts.length === 3) {
      const dayNum = parseInt(parts[2], 10);
      const monthIdx = parseInt(parts[1], 10) - 1;
      const monthName = MONTHS_IT[monthIdx] || '';
      naturalDateIT = `${dayNum} ${monthName}`;
    }
    const dateSearchTarget = `${day.date || ''} ${dateIT} ${dateITWithSlash} ${naturalDateIT} ${day.day_name || ''}`.toLowerCase();
    const matchDate = dateSearchTarget.includes(term) || dateSearchTarget.includes(termWithSlash);
    return matchCorridor || matchDate;
  });

  return (
    <div className="min-h-screen bg-slate-100 text-slate-800 font-sans pb-16">
      {/* HEADER */}
      <header ref={trackHeaderHeight} className="bg-slate-900 text-white border-b border-slate-800 sticky top-0 z-30 shadow-md">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 py-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="p-2.5 bg-blue-600/90 rounded-lg text-white shadow flex items-center justify-center">
              <MountainSnow className="w-6 h-6" />
            </div>
            <div>
              <h1 className="text-lg sm:text-xl font-extrabold tracking-tight">
                TUNNELS CONTROL TOWER
              </h1>
              <div className="flex items-center gap-1.5 flex-wrap">
                <p className="text-xs text-slate-400 font-medium">
                  Monitoraggio Valichi Transalpini &bull; Focus Veicoli Pesanti 44t (escluso ADR e convogli eccezionali)
                </p>
                <div className="relative inline-flex items-center group">
                  <button
                    type="button"
                    aria-label="Informazioni sulla fonte dei dati"
                    className="text-slate-400 hover:text-slate-200 focus:outline-none focus:text-blue-400 transition-colors"
                  >
                    <Info className="w-3.5 h-3.5" />
                  </button>
                  {/* Tooltip a comparsa */}
                  <div className="absolute left-1/2 -translate-x-1/2 top-full mt-2 hidden group-hover:block group-focus-within:block w-72 p-2.5 bg-slate-800 text-slate-200 text-[11px] leading-relaxed rounded-lg shadow-xl border border-slate-700 z-50 pointer-events-none">
                    Le informazioni sono ricercate e sintetizzate automaticamente tramite intelligenza artificiale da fonti web ufficiali. Possono verificarsi imprecisioni od omissioni: verificare sempre sui canali ufficiali.
                    {/* Triangolino freccia superiore */}
                    <div className="absolute bottom-full left-1/2 -translate-x-1/2 border-4 border-transparent border-b-slate-700" />
                  </div>
                </div>
              </div>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs bg-slate-800 px-3 py-2 rounded-lg border border-slate-700 self-start sm:self-auto">
            <Clock className="w-4 h-4 text-blue-400" />
            <span className="text-slate-300">Aggiornato:</span>
            <span className="font-bold text-white whitespace-nowrap">{data.last_updated}</span>
            <span className="whitespace-nowrap">
              <span className="text-slate-300">Prossimo: </span>
              <span className="font-bold text-white">{getNextUpdateLabel()}</span>
            </span>
          </div>
        </div>
        {/* Legenda dei binari su mobile: una volta sola, ferma in alto (le card sono separate) */}
        <div className="md:hidden border-t border-slate-800 px-4 py-1.5 flex items-center gap-3 text-[11px] text-slate-300">
          <span className="font-semibold text-slate-400">Binari:</span>
          <span>sinistra <span className="font-bold text-white">↑ IT→FR</span></span>
          <span>destra <span className="font-bold text-white">↓ FR→IT</span></span>
        </div>
      </header>

      <main className="max-w-7xl mx-auto px-4 sm:px-6 pt-6">
        {/* BARRA FILTRI */}
        <div className="bg-white p-4 rounded-xl border border-slate-200 shadow-sm mb-6 flex flex-col md:flex-row items-center justify-between gap-4">
          <div className="flex items-center gap-1.5 w-full md:w-auto overflow-x-auto pb-1 md:pb-0">
            <button
              onClick={() => setFilterAxis('ALL')}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-bold transition-colors ${
                filterAxis === 'ALL'
                  ? 'bg-slate-900 text-white'
                  : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
              }`}
            >
              Tutti i Valichi
            </button>
            <button
              onClick={() => setFilterAxis('FREJUS')}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-bold transition-colors ${
                filterAxis === 'FREJUS'
                  ? 'bg-blue-600 text-white'
                  : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
              }`}
            >
              Solo Fréjus (A43)
            </button>
            <button
              onClick={() => setFilterAxis('MONTE_BIANCO')}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-bold transition-colors ${
                filterAxis === 'MONTE_BIANCO'
                  ? 'bg-indigo-600 text-white'
                  : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
              }`}
            >
              Solo Monte Bianco (A40)
            </button>
          </div>

          <div className="relative w-full md:w-72">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              placeholder="Cerca Orelle, Charmaix, data..."
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
              className="w-full pl-9 pr-3 py-1.5 text-xs bg-slate-50 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500 focus:bg-white"
            />
          </div>
        </div>

        {/* 1. VISTA DESKTOP (TABELLA ROLLING CONTINUA) */}
        <div className="hidden md:block bg-white rounded-xl border border-slate-200 shadow-sm overflow-visible">
          <table className="w-full text-left border-collapse table-fixed">
            <thead>
              {/* Linee e angoli dell'intestazione stanno sul div interno, non sulla cella: con
                  border-collapse i bordi di una cella sticky non la seguono quando si blocca.
                  La cella ha lo sfondo della pagina, così gli angoli arrotondati restano puliti. */}
              <tr className="text-white text-xs uppercase tracking-wider font-bold">
                <th className="sticky top-(--header-h) z-20 bg-slate-100 p-0 h-px w-44">
                  <div className="h-full flex items-center bg-slate-900 py-3 px-4 rounded-tl-xl border-b border-slate-300">Data</div>
                </th>
                {(filterAxis === 'ALL' || filterAxis === 'FREJUS') && (
                  <th className={`sticky top-(--header-h) z-20 bg-slate-100 p-0 h-px ${filterAxis === 'ALL' ? 'w-[calc((100%-11rem)/2)]' : ''}`}>
                    <div className={`flex items-stretch h-full bg-slate-900 border-l-[3px] border-l-slate-600 border-b border-b-slate-300 ${filterAxis === 'FREJUS' ? 'rounded-tr-xl' : ''}`}>
                    <RailDirectionLabels />
                    <div className="flex items-center gap-2.5 py-3 px-4">
                      <div className="w-14 h-7.5 bg-white p-1 rounded-md shadow-xs shrink-0 flex items-center justify-center">
                        <img
                          src="./logos/sftrf.png"
                          alt="SFTRF"
                          className="max-h-full max-w-full object-contain"
                        />
                      </div>
                      <span className="text-white text-xs uppercase tracking-wider font-bold">
                        Asse Fréjus (A43 &bull; T4 &bull; A32)
                      </span>
                    </div>
                    </div>
                  </th>
                )}
                {(filterAxis === 'ALL' || filterAxis === 'MONTE_BIANCO') && (
                  <th className={`sticky top-(--header-h) z-20 bg-slate-100 p-0 h-px ${filterAxis === 'ALL' ? 'w-[calc((100%-11rem)/2)]' : ''}`}>
                    <div className={`flex items-stretch h-full bg-slate-900 border-l-[3px] border-l-slate-600 border-b border-b-slate-300 rounded-tr-xl`}>
                    <RailDirectionLabels />
                    <div className="flex items-center gap-2.5 py-3 px-4">
                      <div className="w-14 h-7.5 bg-white p-1 rounded-md shadow-xs shrink-0 flex items-center justify-center">
                        <img
                          src="./logos/tmb.png"
                          alt="TMB-GEIE"
                          className="max-h-full max-w-full object-contain"
                        />
                      </div>
                      <span className="text-white text-xs uppercase tracking-wider font-bold">
                        Asse Monte Bianco (A40 &bull; TMB &bull; A5)
                      </span>
                    </div>
                    </div>
                  </th>
                )}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-300 text-xs font-medium">
              {filteredDays.map((day) => {
                const isToday = day.date === todayRome;

                return (
                  <tr 
                    key={day.date} 
                    className={`hover:bg-slate-50/50 transition-colors ${
                      isToday ? 'bg-blue-50/40 border-l-4 border-l-blue-600' : ''
                    }`}
                  >
                    {/* COLONNA DATA */}
                    <td className="py-3.5 px-4 align-top">
                      <div className="flex items-center gap-2">
                        {isToday && (
                          <span className="px-1.5 py-0.5 text-[10px] font-extrabold uppercase bg-blue-600 text-white rounded">
                            Oggi
                          </span>
                        )}
                        <span className="font-bold text-slate-900 text-sm">{day.day_name}</span>
                      </div>
                      <div className="text-slate-500 mt-0.5 font-medium">{formatDateIT(day.date)}</div>
                    </td>

                    {/* COLONNA FREJUS */}
                    {(filterAxis === 'ALL' || filterAxis === 'FREJUS') && (
                      <td className="p-0 h-px align-top">
                        <div className="flex h-full min-h-[110px] items-stretch border-l-[3px] border-l-slate-600">
                          <TimelineRibbon day={day} corridorKey="frejus" />
                          <div className="p-3.5 flex-1 min-w-0">
                            <CorridorContent corridor={day.frejus} corridorKey="frejus" />
                          </div>
                        </div>
                      </td>
                    )}

                    {/* COLONNA MONTE BIANCO */}
                    {(filterAxis === 'ALL' || filterAxis === 'MONTE_BIANCO') && (
                      <td className="p-0 h-px align-top">
                        <div className="flex h-full min-h-[110px] items-stretch border-l-[3px] border-l-slate-600">
                          <TimelineRibbon day={day} corridorKey="monte_bianco" />
                          <div className="p-3.5 flex-1 min-w-0">
                            <CorridorContent corridor={day.monte_bianco} corridorKey="monte_bianco" />
                          </div>
                        </div>
                      </td>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {/* 2. VISTA MOBILE */}
        <div className="md:hidden space-y-3">
          {filteredDays.map((day) => {
            const isToday = day.date === todayRome;

            return (
              <div 
                key={day.date}
                className={`bg-white rounded-xl border shadow-sm p-4 ${
                  isToday ? 'border-blue-500 ring-1 ring-blue-500' : 'border-slate-200'
                }`}
              >
                <div className="flex items-center justify-between pb-2 mb-3 border-b border-slate-100">
                  <div className="flex items-center gap-2">
                    <Calendar className="w-4 h-4 text-slate-400" />
                    <span className="font-bold text-slate-900 text-sm">
                      {day.day_name} {formatDateIT(day.date)}
                    </span>
                  </div>
                  {isToday && (
                    <span className="px-2 py-0.5 text-[10px] font-extrabold uppercase bg-blue-600 text-white rounded">
                      Oggi
                    </span>
                  )}
                </div>

                <div className="space-y-3">
                  {/* Fréjus Mobile */}
                  {(filterAxis === 'ALL' || filterAxis === 'FREJUS') && (
                    <div className="rounded-lg bg-slate-50 border border-slate-200 overflow-hidden flex items-stretch min-h-[90px]">
                      <TimelineRibbon day={day} corridorKey="frejus" />
                      <div className="p-3 flex-1 min-w-0">
                        <div className="flex items-center gap-2 mb-1.5">
                          <div className="w-12 h-6 bg-white p-0.5 rounded border border-slate-200/90 shadow-2xs shrink-0 flex items-center justify-center">
                            <img
                              src="./logos/sftrf.png"
                              alt="SFTRF"
                              className="max-h-full max-w-full object-contain"
                            />
                          </div>
                          <span className="text-[11px] font-extrabold uppercase tracking-wide text-slate-700">
                            Asse Fréjus
                          </span>
                        </div>
                        <CorridorContent corridor={day.frejus} corridorKey="frejus" />
                      </div>
                    </div>
                  )}

                  {/* Monte Bianco Mobile */}
                  {(filterAxis === 'ALL' || filterAxis === 'MONTE_BIANCO') && (
                    <div className="rounded-lg bg-slate-50 border border-slate-200 overflow-hidden flex items-stretch min-h-[90px]">
                      <TimelineRibbon day={day} corridorKey="monte_bianco" />
                      <div className="p-3 flex-1 min-w-0">
                        <div className="flex items-center gap-2 mb-1.5">
                          <div className="w-12 h-6 bg-white p-0.5 rounded border border-slate-200/90 shadow-2xs shrink-0 flex items-center justify-center">
                            <img
                              src="./logos/tmb.png"
                              alt="TMB-GEIE"
                              className="max-h-full max-w-full object-contain"
                            />
                          </div>
                          <span className="text-[11px] font-extrabold uppercase tracking-wide text-slate-700">
                            Asse Monte Bianco
                          </span>
                        </div>
                        <CorridorContent corridor={day.monte_bianco} corridorKey="monte_bianco" />
                      </div>
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>

        {/* FOOTER */}
        <div className="mt-8 pt-6 border-t border-slate-200 text-xs text-slate-500">
          <p className="font-bold uppercase tracking-wider mb-2 text-slate-600">Fonti Ufficiali Monitorate:</p>
          <div className="flex flex-wrap gap-x-4 gap-y-2">
            <a href="https://www.sftrf.fr" target="_blank" rel="noreferrer" className="hover:text-blue-600 flex items-center gap-1">
              SFTRF (Fréjus/A43) <ExternalLink className="w-3 h-3" />
            </a>
            <a href="https://www.sitaf.it" target="_blank" rel="noreferrer" className="hover:text-blue-600 flex items-center gap-1">
              SITAF (T4/A32) <ExternalLink className="w-3 h-3" />
            </a>
            <a href="https://www.aprr.fr" target="_blank" rel="noreferrer" className="hover:text-blue-600 flex items-center gap-1">
              APRR (A43) <ExternalLink className="w-3 h-3" />
            </a>
            <a href="https://www.tunnelmb.net/it-IT/interruzioni-e-previsioni" target="_blank" rel="noreferrer" className="hover:text-blue-600 flex items-center gap-1">
              TMB-GEIE (Monte Bianco) <ExternalLink className="w-3 h-3" />
            </a>
            <a href="https://www.atmb.com" target="_blank" rel="noreferrer" className="hover:text-blue-600 flex items-center gap-1">
              ATMB (A40/RN205) <ExternalLink className="w-3 h-3" />
            </a>
            <a href="https://www.ravspa.it" target="_blank" rel="noreferrer" className="hover:text-blue-600 flex items-center gap-1">
              RAV S.p.A. (A5 Aosta-TMB) <ExternalLink className="w-3 h-3" />
            </a>
            <a href="https://www.sav-a5.it" target="_blank" rel="noreferrer" className="hover:text-blue-600 flex items-center gap-1">
              SAV S.p.A. (A5 Quincinetto-Aosta) <ExternalLink className="w-3 h-3" />
            </a>
            <a href="https://www.cciss.it" target="_blank" rel="noreferrer" className="hover:text-blue-600 flex items-center gap-1">
              CCISS Viaggiare Informati <ExternalLink className="w-3 h-3" />
            </a>
            <a href="https://www.bison-fute.gouv.fr" target="_blank" rel="noreferrer" className="hover:text-blue-600 flex items-center gap-1">
              Bison Futé <ExternalLink className="w-3 h-3" />
            </a>
          </div>
        </div>
      </main>
    </div>
  );
}
# Creator Turbo: logica di Riccardo per la Creator 5 Pro sopra OpenCreator.
#
# Caricato dalla sezione [rc_turbo] di config/creator-turbo.cfg.
# Non modifica nessun file di OpenCreator: aggancia i loro comandi al
# momento di "klippy:ready" e aggiunge comandi propri (prefisso RC_).
#
# Funzioni (ognuna con il suo interruttore nella sezione [rc_turbo]):
#   limite_ugelli      al massimo N ugelli in riscaldamento insieme
#   guardia_camera     camera: abbassa il target prima del blocco E0077
#   spurgo_prima_presa spurgo + pulizia alla prima presa di ogni testina
#   carico             RC_CARICA / CARICA_Tn e aggancio al "Load" di OpenCreator
#   tabella_z_piatto   Z offset tarato per temperatura del piatto
#   tabella_z_ugello   Z offset tarato per temperatura dell'ugello, per testina
#   riserva_mesh       a livellamento spento carica la mesh base nominata
#   tempi              tempo di ogni fase in console e in rc_tempi.csv
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import collections
import json
import logging
import math
import os
import re
import time

EXTRUDERS = ('extruder', 'extruder1', 'extruder2', 'extruder3')
TABELLA_Z = 'rc_tabella_z.json'
FILE_TEMPI = 'rc_tempi.csv'
FILE_ORE = 'rc_ore_testine.json'
# Orca scrive le impostazioni in fondo al file: basta leggerne la coda.
CODA_FILE = 256 * 1024
# Lo stock corregge al massimo 0,08 mm: oltre 0,15 mm e' un errore di
# taratura, non la realta'.
LIMITE_TABELLA = 0.15


def tool_of(heater_name):
    """'extruder' -> 0, 'extruder2' -> 2, altro -> None."""
    if heater_name not in EXTRUDERS:
        return None
    return EXTRUDERS.index(heater_name)


def heater_of(tool):
    return EXTRUDERS[tool]


def interpola(punti, x):
    """Interpolazione lineare su {temperatura: valore}; costante fuori."""
    if not punti:
        return None
    xs = sorted(punti)
    if x <= xs[0]:
        return punti[xs[0]]
    if x >= xs[-1]:
        return punti[xs[-1]]
    for a, b in zip(xs, xs[1:]):
        if a <= x <= b:
            return punti[a] + (punti[b] - punti[a]) * (x - a) / (b - a)
    return punti[xs[-1]]


def torre_da_testo(testo):
    """1/0 se le impostazioni di Orca in coda al G-code accendono la torre,
    None se il file non lo dice. E' solo l'interruttore: se la torre c'e'
    davvero lo dice file_ha_torre()."""
    trovato = None
    for m in re.finditer(r'^[ \t]*;[ \t]*(enable_prime_tower|wipe_tower)'
                         r'[ \t]*=[ \t]*(\S+)', testo, re.M):
        trovato = m.group(2).strip().lower() in ('1', 'true')
    return trovato


def scegli_profilo(profili, base, temp_piatto):
    """Profilo di mesh salvato da caricare. RC_MESH_BASE salva 'base_60',
    'base_110'... (una per temperatura del piatto): si prende quello con la
    temperatura piu' vicina a quella della stampa. 'base' senza numero
    (vecchio nome) va bene se non ce ne sono altri. None se non c'e' niente."""
    numerati = {}
    for nome in profili:
        m = re.match(r'^%s_(\d+)$' % re.escape(base), nome)
        if m:
            numerati[nome] = float(m.group(1))
    if numerati:
        if temp_piatto and temp_piatto > 0:
            return min(numerati, key=lambda n: (abs(numerati[n] - temp_piatto),
                                                 numerati[n]))
        return min(numerati, key=lambda n: numerati[n])
    return base if base in profili else None


SEGNI_TORRE = (b'; WIPE_TOWER_START', b';TYPE:Prime tower',
               b'; CP TOOLCHANGE START')


def file_ha_torre(percorso, blocco=1024 * 1024):
    """True se nel G-code c'e' davvero la torre, False se no, None se il file
    non si legge. Serve perche' l'interruttore da solo non basta: stampando
    per oggetto le versioni vecchie di Orca lo lasciano acceso senza fare la
    torre, la 2.5 invece la fa. Si ferma al primo segno trovato."""
    coda = max(len(x) for x in SEGNI_TORRE)
    try:
        with open(percorso, 'rb') as f:
            prima = b''
            while True:
                pezzo = f.read(blocco)
                if not pezzo:
                    return False
                cerca = prima + pezzo
                if any(x in cerca for x in SEGNI_TORRE):
                    return True
                prima = cerca[-coda:]
    except OSError:
        return None


def materiali_da_testo(testo):
    """'; filament_type = ASA;PETG;PLA;PLA' -> ['ASA', 'PETG', 'PLA', 'PLA']."""
    trovati = None
    for m in re.finditer(r'^[ \t]*;[ \t]*filament_type[ \t]*=[ \t]*(.+)$',
                         testo, re.M):
        trovati = [v.strip().strip('"').upper()
                   for v in m.group(1).split(';')]
    return trovati or []


# Nomi dei colori per la finestra "Abbina colori" (Fluidd mostra solo testo)
COLORI_NOMI = (
    ('Nero', (0, 0, 0), '\u26ab'), ('Bianco', (255, 255, 255), '\u26aa'),
    ('Grigio', (128, 128, 128), ''), ('Argento', (192, 192, 192), ''),
    ('Rosso', (210, 20, 20), '\U0001f534'), ('Arancione', (255, 130, 0), '\U0001f7e0'),
    ('Giallo', (255, 215, 0), '\U0001f7e1'), ('Oro', (200, 160, 50), '\U0001f7e1'),
    ('Verde', (20, 150, 40), '\U0001f7e2'), ('Verde chiaro', (130, 220, 80), '\U0001f7e2'),
    ('Azzurro', (70, 170, 255), '\U0001f535'), ('Blu', (20, 50, 190), '\U0001f535'),
    ('Viola', (130, 40, 190), '\U0001f7e3'), ('Rosa', (255, 140, 190), ''),
    ('Salmone', (250, 160, 140), ''), ('Marrone', (120, 70, 20), '\U0001f7e4'),
    ('Beige', (225, 200, 160), ''))


def rgb_da_hex(colore):
    c = str(colore or '').strip().lstrip('#')
    if len(c) == 8:
        c = c[:6]
    if not re.match(r'^[0-9a-fA-F]{6}$', c):
        return None
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _colore_vicino(colore):
    rgb = rgb_da_hex(colore)
    if rgb is None:
        return None
    return min(COLORI_NOMI, key=lambda c: sum((a - b) ** 2 for a, b in zip(c[1], rgb)))


def nome_colore(colore):
    """'#D80000' -> 'Rosso' (con il pallino quando esiste); '' se manca."""
    vicino = _colore_vicino(colore)
    if vicino is None:
        return ''
    nome, _, pallino = vicino
    return ('%s %s' % (pallino, nome)) if pallino else nome


def pallino_colore(colore):
    """Solo il pallino colorato ('' se il colore non ne ha uno)."""
    vicino = _colore_vicino(colore)
    return vicino[2] if vicino else ''


def distanza_colori(a, b):
    ra, rb = rgb_da_hex(a), rgb_da_hex(b)
    if ra is None or rb is None:
        return None
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(ra, rb)))


def filamenti_da_testo(testo):
    """Dalla coda del G-code di Orca: colori, materiali, grammi e tempo."""
    def ultima(chiave):
        trovato = None
        for m in re.finditer(r'^[ \t]*;[ \t]*' + chiave + r'[ \t]*=[ \t]*(.+)$',
                             testo, re.M):
            trovato = m.group(1).strip()
        return trovato
    colori = [c.strip().strip('"') for c in (ultima('filament_colour') or '').split(';')
              if c.strip()]
    pesi = []
    for v in (ultima(r'filament used \[g\]') or '').split(','):
        try:
            pesi.append(float(v))
        except ValueError:
            pass
    tempo = ultima(r'estimated printing time \(normal mode\)') or ''
    return {'colori': colori, 'tipi': materiali_da_testo(testo), 'pesi': pesi,
            'tempo': tempo}


# Orca, progetti a piu' piatti: x/y_after_toolchange (usati nel blocco
# "G-code cambio filamento") escono nelle coordinate della scena, spostati
# della posizione del piatto; il passo tra i piatti e' il lato x 1,2.
# Visto il 14/12/2026: piatto 4 di 256 mm -> X +307,2 e Y -307,2 su tutte
# le 452 mosse di cambio (X496.95 Y-68.27 invece di X189.75 Y238.93).
PASSO_PIATTI = 1.2


def area_da_testo(testo):
    """(x0, y0, x1, y1) da '; printable_area = 0x0,256x0,256x256,0x256'."""
    trovato = None
    for m in re.finditer(r'^;[ \t]*printable_area[ \t]*=[ \t]*(.+)$', testo, re.M):
        trovato = m.group(1)
    if not trovato:
        return None
    try:
        punti = [tuple(float(v) for v in p.strip().split('x'))
                 for p in trovato.split(',')]
        xs = [p[0] for p in punti]
        ys = [p[1] for p in punti]
    except (ValueError, IndexError):
        return None
    area = (min(xs), min(ys), max(xs), max(ys))
    if area[2] - area[0] < 50. or area[3] - area[1] < 50.:
        return None
    return area


def riporta_coordinata(v, inizio, fine):
    """Toglie lo spostamento del piatto di Orca; None se non torna sul piatto."""
    passo = (fine - inizio) * PASSO_PIATTI
    n = v - math.floor((v - inizio) / passo) * passo
    if inizio - 0.5 <= n <= fine + 0.5:
        return n
    return None


def leggi_materiali(testo):
    """'PLA:220, PETG:240' -> {'PLA': 220.0, 'PETG': 240.0}."""
    tabella = {}
    for voce in testo.split(','):
        voce = voce.strip()
        if not voce:
            continue
        nome, _, valore = voce.partition(':')
        tabella[nome.strip().upper()] = float(valore)
    return tabella


class RCTurbo:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.abbina = None  # finestra "Abbina colori"
        cfg_file = self.printer.get_start_args().get('config_file', '')
        self.cartella = os.path.dirname(cfg_file) or '.'

        # --- interruttori -------------------------------------------------
        self.limite_ugelli = config.getboolean('limite_ugelli', True)
        self.guardia_camera = config.getboolean('guardia_camera', True)
        self.spurgo_prima_presa = config.getboolean('spurgo_prima_presa',
                                                    True)
        self.carico = config.getboolean('carico', False)
        self.pulizia_cambio = config.getboolean('pulizia_cambio', False)
        self.attesa_materiali = config.getboolean('attesa_materiali', False)
        self.temp_attesa = leggi_materiali(config.get(
            'temperature_attesa', 'PLA:140, PETG:160, ASA:170, ABS:170'))
        # Dopo un cambio con torre: mm in piu' alla prima ripresa (de-retract)
        # per il materiale che nel dock ha colato e lascia l'ugello mezzo vuoto
        self.ripresa_cambio = config.getboolean('ripresa_cambio', False)
        self.ripresa_extra = leggi_materiali(config.get(
            'ripresa_extra', 'PETG:0.5'))
        for k, v in self.ripresa_extra.items():
            if not -2. <= v <= 2.:
                raise config.error('ripresa_extra %s: tra -2 e 2 mm' % k)
        self.ripresa = 0.
        self.riprese_fatte = 0
        # Con la torre la ripresa di Orca (G1 E3 da ferma nello stesso punto a
        # ogni cambio) faceva un puntino che cresceva: si rimette invece
        # durante le prime righe di spurgo, al massimo questi mm di filamento
        # per mm di riga, con l'ugello che si muove.
        self.ripresa_in_movimento = config.getboolean('ripresa_in_movimento',
                                                      True)
        self.ripresa_per_mm = config.getfloat('ripresa_per_mm', 0.2,
                                              minval=0.05, maxval=1.)
        self.ripresa_armata = False
        self.ripresa_mobile = 0.
        self.riprese_perse = 0
        # Anche la testina che lascia la torre: Orca finisce lo spurgo con
        # M400 + G1 E-3 da ferma. Con la torre l'M400 di fine spurgo non
        # ferma e i 3 mm si ritraggono sui movimenti che seguono (spirale di
        # sollevamento), ritrazione_per_mm mm di filamento per mm di strada.
        self.ritrazione_in_movimento = config.getboolean(
            'ritrazione_in_movimento', True)
        self.ritrazione_per_mm = config.getfloat('ritrazione_per_mm', 1.,
                                                 minval=0.2, maxval=3.)
        self.rampa_vista = False
        self.m400_sospeso = False
        self.ritrazione_mobile = 0.
        self.ritrazioni_mobili = 0
        # Mosse fuori dalla macchina per il difetto di Orca con piu' piatti
        self.area_file = None
        self.mosse_riportate = 0
        self.pulizia_cambio_z_max = config.getfloat('pulizia_cambio_z_max',
                                                    120., minval=0.)
        # Senza torre: spurgo nello scivolo a ogni cambio, ma la passata sul
        # silicone (Z ~1,3: il piatto risale fin quasi all'ugello) solo finche'
        # il pezzo e' basso. Sopra: piu' tempo e rischio che un pezzo alto
        # vicino al bordo davanti tocchi la traversa.
        self.spurgo_pulizia_z_max = config.getfloat('spurgo_pulizia_z_max',
                                                    20., minval=0.)
        self.spurgo_recupero_mm = config.getfloat('spurgo_recupero_mm', 5.,
                                                  minval=0., maxval=10.)
        # OpenCreator al cambio va verso il dock all'altezza dello strato
        # (alza solo sotto i 10 mm) e AFC alza 0,4 mm solo al ritorno: sopra
        # una torre alta l'ugello prende di lato i grumi del bordo e la butta
        # giu'. Prima del cambio si alza di questo (AFC poi riporta giu').
        self.sollevamento_cambio_mm = config.getfloat(
            'sollevamento_cambio_mm', 2., minval=0., maxval=5.)
        # ...e intanto si sposta verso i dock (X+): niente salita da fermo
        # sopra la torre. 0 = salita in verticale come prima.
        self.sollevamento_cambio_dx = config.getfloat(
            'sollevamento_cambio_dx', 8., minval=0., maxval=30.)
        # ...fino alla corsia dei dock (X250): nessuna sosta sopra la torre.
        self.sollevamento_fino_ai_dock = config.getboolean(
            'sollevamento_fino_ai_dock', True)
        # La testina appena presa finisce di scaldarsi vicino al dock, non
        # ferma sopra la torre (l'M109 di Orca dopo il cambio).
        self.scalda_al_dock = config.getboolean('scalda_al_dock', True)
        self.tabella_z_piatto = config.getboolean('tabella_z_piatto', False)
        # Al posto del -0,08 fisso di OpenCreator con piatto >= 100 C
        # (negativo = ugello piu' vicino). Vuoto = come OpenCreator.
        self.piatto_caldo_mm = config.getfloat('piatto_caldo_mm', None,
                                               minval=-0.15, maxval=0.05)
        self.tabella_z_ugello = config.getboolean('tabella_z_ugello', False)
        self.riserva_mesh = config.getboolean('riserva_mesh', False)
        self.tempi = config.getboolean('tempi', True)
        self.preriscaldo_partenza = config.getboolean('preriscaldo_partenza',
                                                      False)
        # Mesh di tutto il piatto a ogni stampa invece di quella adattiva:
        # copre anche torre e linea di innesco, che con il piatto inclinato
        # fuori dalla zona del pezzo vengono schiacciate o arate.
        self.mesh_completa = config.getboolean('mesh_completa', False)
        self.mesh_completa_punti = config.getint('mesh_completa_punti', 5,
                                                 minval=4, maxval=10)
        self.preriscaldo_temp = config.getfloat('preriscaldo_partenza_temp',
                                                150., minval=100.,
                                                maxval=180.)
        self.piatto_giu = config.getboolean('piatto_giu_fine', False)
        self.piatto_giu_mm = config.getfloat('piatto_giu_mm', 50., minval=0.,
                                             maxval=250.)

        # --- limite ugelli ------------------------------------------------
        self.max_ugelli = config.getint('max_ugelli_in_riscaldamento', 2,
                                        minval=1, maxval=4)
        self.banda = config.getfloat('banda_riscaldamento', 5., minval=0.)

        # --- guardia camera -----------------------------------------------
        self.camera_nome = config.get('camera_riscaldatore', 'chamber_heater')
        self.camera_saturo = config.getfloat('camera_saturazione', 0.95,
                                             minval=0.5, maxval=1.)
        self.camera_anticipo = config.getfloat('camera_anticipo', 1.,
                                               minval=0.)
        self.camera_conferma = config.getfloat('camera_conferma_s', 20.,
                                               minval=1.)
        self.camera_calo_max = config.getfloat('camera_calo_max_c_min', 2.,
                                               above=0.)
        self.camera_riduzione_max = config.getfloat('camera_riduzione_max',
                                                    10., minval=0.)
        self.camera_minimo = config.getfloat('camera_minimo', 45.)

        # --- spurgo, pulizia, carico, taratura ---------------------------
        # Letti dalle macro tramite printer.rc_turbo: un solo posto.
        self.valori = {}
        for nome, default in (
                ('spurgo_prima_mm', 25.), ('spurgo_cambio_mm', 12.),
                ('spurgo_velocita', 3.), ('alzata_cambio', 2.),
                ('pulizia_passate', 0), ('pulizia_dx', 5.),
                # Tergino: coordinate di C5_NOZZLE_WIPE_TEST di
                # OpenCreator, non il punto di raffreddamento.
                ('pulizia_x', 264.), ('pulizia_y', 2.),
                ('pulizia_z', 2.462),
                ('pulizia_velocita', 3000.), ('pulizia_ventola', 0.),
                ('pulizia_raffredda', 0.), ('pulizia_quota_uscita', 10.),
                ('carico_aumento', 30.), ('carico_temp_max', 300.),
                ('carico_veloce_mm', 250.), ('carico_veloce_v', 5.),
                ('carico_lento_mm', 45.), ('carico_lento_v', 3.),
                ('carico_attesa_s', 120.), ('carico_inserimento_s', 3.),
                ('carico_raffredda', 0.),
                ('tara_soak_s', 300.), ('tara_ugello', 220.),
                ('tara_lato_mm', 30.), ('tara_linea_mm', 0.5),
                ('tara_layer_mm', 0.2), ('tara_velocita', 25.),
                ('tara_recupero_mm', 5.), ('tara_filamento_mm', 1.75),
                ('tara_ugello_soak_s', 60.), ('tara_ugello_tocchi', 3),
                ('tara_ugello_spurgo_mm', 10.),
                ('tara_ugello_scarto_tocchi', 0.02),
                ('tara_ugello_scarto_freddo', 0.01),
                ('tara_ugello_margine_freddo', 5.),
                ('mesh_base_soak_s', 300.),
                ('attesa_piatto_caldo_da', 80.),
                ('attesa_piatto_caldo_s', 90.)):
            if isinstance(default, int):
                self.valori[nome] = config.getint(nome, default, minval=0)
            else:
                self.valori[nome] = config.getfloat(nome, default)
        self.mesh_riserva = config.get('mesh_profilo_riserva', 'rc_base')
        self.temp_tara_ugello = [float(x) for x in config.get(
            'tara_ugello_temperature', '220, 260, 300').split(',')
            if x.strip()]
        self.materiali = leggi_materiali(config.get(
            'temperature_materiali', 'DEFAULT:220'))
        if 'DEFAULT' not in self.materiali:
            raise config.error("temperature_materiali: manca DEFAULT")

        # --- stato --------------------------------------------------------
        self.in_partenza = False
        self.mesh_fatta = False
        self.in_cambio = False
        self.pronte = set()          # testine gia' spurgate in questa stampa
        self.temp_testine = {}       # temperature di stampa dal file
        self.torre_file = None       # dal G-code
        self.materiali_file = []     # filament_type dal G-code, per testina
        self.torre_forzata = None    # RC_TORRE ATTIVA=0/1
        self.in_coda = collections.OrderedDict()   # nome -> (heater, temp)
        self.camera = {'target_originale': None, 'raggiunto': False,
                       'ultimo_target': 0., 'sotto_da': None,
                       'storia': collections.deque(maxlen=180),
                       'avvisato_minimo': False}
        self.taratura = None         # dati di RC_TARA_Z in corso
        self.testina_z = None        # testina di cui OpenCreator calcola lo Z
        self.avvisi_ugello = set()
        self.tabella_z, self.tabella_ugello = self._carica_tabella_z()
        self.ore = self._carica_ore()       # ore di stampa per testina
        self.usate_stampa = set()
        self.promemoria_ore = config.getfloat('tara_ugello_promemoria_ore',
                                              500., minval=0.)
        self.fasi = []               # (nome, secondi) della partenza
        self.cambi = []              # secondi di ogni cambio in stampa
        self.ultima_testina = None   # testina montata dall'ultimo cambio
        self.inizio_stampa = None
        self.pheaters = None
        self.orig_set_temperature = None

        self.printer.register_event_handler('klippy:ready', self._pronto)
        self.printer.register_event_handler('klippy:shutdown',
                                            self._spegnimento)
        for nome, funz, desc in (
                ('RC_STATO', self.cmd_stato, 'Stato di Creator Turbo'),
                ('RC_TORRE', self.cmd_torre,
                 'ATTIVA=1/0/AUTO: torre di spurgo per questa stampa'),
                ('RC_ATTENDI_FILAMENTO', self.cmd_attendi_filamento,
                 'T=n [TIMEOUT=s]: aspetta il filamento nel sensore'),
                ('RC_VERIFICA_FILAMENTO', self.cmd_verifica_filamento,
                 'T=n: controlla che il sensore veda il filamento'),
                ('RC_ATTESA', self.cmd_attesa,
                 'SECONDI=s [MOTIVO=...]: attesa senza bloccare l\'MCU'),
                ('RC_TARA_Z', self.cmd_tara_z,
                 'TEMP=piatto [TOOL=0] [HOTEND=220]: taratura Z guidata'),
                ('RC_TARA_Z_SALVA', self.cmd_tara_z_salva,
                 'Salva il baby-step della taratura in corso'),
                ('RC_TARA_Z_ANNULLA', self.cmd_tara_z_annulla,
                 'Annulla la taratura Z in corso'),
                ('RC_TABELLA_Z', self.cmd_tabella_z,
                 '[CANCELLA=temp|TUTTO] [CANCELLA_UGELLO=1..4]: tabelle Z'),
                ('RC_Z_TESTINA', self.cmd_z_testina,
                 '[TESTINA=1..4] [Z=mm | AGGIUNGI=mm]: correzione Z fissa '
                 'per testina (zoffset.json di OpenCreator)'),
                ('RC_ABBINA', self.cmd_abbina,
                 'Finestra: filamenti del file -> testine reali, poi stampa'),
                ('RC_TARA_UGELLO', self.cmd_tara_ugello,
                 'TOOL=n o TOOLS=0,2|ALL BUILDPLATE_REMOVED=1: ugello '
                 'sul piattello a caldo')):
            self.gcode.register_command(nome, funz, desc=desc)

    # ------------------------------------------------------------------
    # Avvio: aggancio ai comandi di OpenCreator
    # ------------------------------------------------------------------
    def _pronto(self):
        self.pheaters = self.printer.lookup_object('heaters')
        if self.limite_ugelli:
            self.orig_set_temperature = self.pheaters.set_temperature
            self.pheaters.set_temperature = self._set_temperature
            orig_off = self.pheaters.turn_off_all_heaters

            def spegni_tutto(print_time=0.):
                self.in_coda.clear()
                return orig_off(print_time)
            self.pheaters.turn_off_all_heaters = spegni_tutto
            self.reactor.register_timer(self._tick_coda, self.reactor.NOW)
        if self.guardia_camera:
            self.reactor.register_timer(self._tick_camera, self.reactor.NOW)
        self._aggancia('_C5_PRINT_START_AFTER_BOOT', self._attorno_partenza)
        self._aggancia('C5_TOOL_SELECT', self._attorno_cambio)
        self._aggancia('C5_PRINT_STOP', self._attorno_fine)
        self._aggancia('BED_MESH_PROFILE', self._attorno_profilo_mesh)
        if self.riserva_mesh:
            self._aggancia('BED_MESH_CLEAR', self._attorno_mesh_pulita)
            self._aggancia('_OC_START_CHECK', self._attorno_controllo_partenza)
        self._aggancia('C5_LOAD_FILAMENT', self._attorno_carico_oc)
        self._aggancia('C5_AUTO_NOZZLE_Z', self._attorno_z_testina)
        self._aggancia('C5_PRINT_Z_PLAN', self._attorno_piano_z)
        self._aggancia('C5_BED_SOAK', self._attorno_attesa_piatto)
        self._aggancia('C5_HOME_FOR_PRINT', self._attorno_homing)
        self._aggancia('C5_LOWER_BED', self._attorno_piatto_giu)
        self._aggancia('BED_MESH_CALIBRATE', self._attorno_mesh)
        if self.ripresa_cambio or self.spurgo_prima_presa:
            self._aggancia('G1', self._attorno_g1)
            if self.ritrazione_in_movimento:
                self._aggancia('SET_PRESSURE_ADVANCE', self._attorno_pa)
                self._aggancia('M400', self._attorno_m400)
        for nome, etichetta in (('LINE_PURGE', 'linea di innesco'),
                                ('C5_TOOL_PURGE', 'spurgo')):
            self._aggancia(nome, self._solo_tempo(etichetta))
        tc = self.printer.lookup_object('creator5_toolchanger', None)
        if tc is not None and hasattr(tc, '_print_correction'):
            orig = tc._print_correction

            def correzione(hotend, temp_coefficient, bed, first_layer):
                return self._correzione_z(orig, hotend, temp_coefficient,
                                          bed, first_layer)
            tc._print_correction = correzione
        else:
            logging.warning('rc_turbo: creator5_toolchanger senza '
                            '_print_correction, tabella Z non agganciata')

    def _aggancia(self, nome, attorno):
        vecchio = self.gcode.register_command(nome, None)
        if vecchio is None:
            logging.warning('rc_turbo: comando %s non trovato', nome)
            return
        aiuto = getattr(self.gcode, 'gcode_help', {}).get(nome)

        def nuovo(gcmd):
            return attorno(vecchio, gcmd)
        self.gcode.register_command(nome, nuovo, desc=aiuto)

    def _spegnimento(self):
        self.in_coda.clear()

    # ------------------------------------------------------------------
    # Utilita'
    # ------------------------------------------------------------------
    def _ora(self):
        return self.reactor.monotonic()

    def _info(self, msg):
        self.gcode.respond_info('Creator Turbo: ' + msg)

    def _stato_stampa(self):
        stats = self.printer.lookup_object('print_stats', None)
        if stats is None:
            return 'standby'
        return stats.get_status(self._ora()).get('state', 'standby')

    def _interruttore(self, nome):
        obj = self.printer.lookup_object('output_pin ' + nome, None)
        if obj is None:
            return False
        try:
            return bool(obj.get_status(self._ora()).get('value'))
        except Exception:
            return False

    def _attendi_movimenti(self):
        self.printer.lookup_object('toolhead').wait_moves()

    def _durata(self, secondi):
        secondi = int(round(secondi))
        if secondi < 60:
            return '%d s' % secondi
        return '%d:%02d' % (secondi // 60, secondi % 60)

    def _registra_tempo(self, fase, secondi):
        if not self.tempi:
            return
        self._info('[tempi] %s %s' % (fase, self._durata(secondi)))
        if self.in_partenza:
            self.fasi.append((fase, secondi))
        try:
            sd = self.printer.lookup_object('virtual_sdcard', None)
            nome = os.path.basename(sd.file_path() or '') if sd else ''
            percorso = os.path.join(self.cartella, FILE_TEMPI)
            nuovo = not os.path.exists(percorso)
            with open(percorso, 'a') as f:
                if nuovo:
                    f.write('data;file;fase;secondi\n')
                f.write('%s;%s;%s;%.1f\n' % (
                    time.strftime('%Y-%m-%d %H:%M:%S'),
                    nome.replace(';', ','), fase, secondi))
        except Exception:
            logging.exception('rc_turbo: scrittura tempi')

    def _comando_mesh_completa(self, gcmd):
        # Resta ADAPTIVE=1, cosi' Klipper non salva il profilo (niente
        # SAVE_CONFIG in sospeso e il profilo 'default' non viene toccato),
        # ma con un margine enorme l'area si allarga fino ai limiti di
        # [bed_mesh] (tutto il piatto) e PROBE_COUNT fissa i punti.
        p = dict(gcmd.get_command_parameters())
        for k in ('ADAPTIVE_MARGIN', 'PROBE_COUNT', 'MESH_MIN', 'MESH_MAX'):
            p.pop(k, None)
        n = self.mesh_completa_punti
        p['ADAPTIVE'] = '1'
        p['ADAPTIVE_MARGIN'] = '1000'
        p['PROBE_COUNT'] = '%d,%d' % (n, n)
        riga = 'BED_MESH_CALIBRATE ' + ' '.join(
            '%s=%s' % (k, v) for k, v in p.items())
        return self.gcode.create_gcode_command('BED_MESH_CALIBRATE', riga, p)

    def _attorno_mesh(self, vecchio, gcmd):
        adattiva = str(gcmd.get_command_parameters().get(
            'ADAPTIVE', '0')).strip() not in ('', '0')
        if self.mesh_completa and self.in_partenza and adattiva:
            n = self.mesh_completa_punti
            self._info('mesh di tutto il piatto %dx%d (mesh_completa)' % (n, n))
            gcmd = self._comando_mesh_completa(gcmd)
        try:
            self._solo_tempo('mesh')(vecchio, gcmd)
        finally:
            self.mesh_fatta = True

    def _temp_preriscaldo(self, nome, temp):
        # OpenCreator, in partenza e fino alla mesh, porta le testine a
        # min(100 C, stampa). Con il preriscaldo acceso: min(150 C, stampa).
        # Dopo la mesh (testine in attesa, riscaldo finale) non si tocca.
        if (not self.preriscaldo_partenza or not self.in_partenza
                or self.mesh_fatta or nome not in EXTRUDERS):
            return temp
        stampa = self.temp_testine.get(tool_of(nome), 0.)
        if stampa > 100. and abs(temp - min(100., stampa)) < 0.5:
            return min(self.preriscaldo_temp, stampa)
        return temp

    def _attorno_homing(self, vecchio, gcmd):
        # OpenCreator, prima dell'homing di partenza, porta la testina di
        # stampa (e una seconda) a 100 C mentre scalda il piatto. Con il
        # preriscaldo acceso quelle due salgono invece a preriscaldo_temp
        # (mai oltre la temperatura di stampa): stesse 2 testine, quindi
        # stesso carico sull'alimentatore, ma 50 C in piu' gia' fatti
        # mentre si aspetta piatto, attesa e mesh. Le testine sono nel dock:
        # a 150 C PLA/PETG/ASA non colano.
        if self.in_partenza and self.preriscaldo_partenza:
            ora = self._ora()
            for i in range(4):
                nome = 'extruder' if i == 0 else 'extruder%d' % i
                h = self.pheaters.heaters.get(nome)
                if h is None:
                    continue
                target = h.get_temp(ora)[1]
                stampa = self.temp_testine.get(i, 0.)
                nuovo = min(self.preriscaldo_temp, stampa)
                if abs(target - 100.) < 0.5 and nuovo > target:
                    self.pheaters.set_temperature(h, nuovo)
        self._solo_tempo('homing')(vecchio, gcmd)

    def _attorno_piatto_giu(self, vecchio, gcmd):
        # A fine stampa OpenCreator abbassa il piatto fino a Z lower_bed_z
        # (in fondo). Qui solo piatto_giu_mm sotto il pezzo, mai oltre il
        # loro limite (che sta 2 mm sopra il finecorsa): un pezzo alto
        # scende quanto puo'.
        tc = self.printer.lookup_object('creator5_toolchanger', None)
        limite = getattr(tc, 'lower_bed_z', None)
        if not self.piatto_giu or limite is None:
            return vecchio(gcmd)
        toolhead = self.printer.lookup_object('toolhead')
        z = toolhead.get_position()[2]
        tc.lower_bed_z = min(limite, z + self.piatto_giu_mm)
        try:
            vecchio(gcmd)
        finally:
            tc.lower_bed_z = limite

    def _attorno_attesa_piatto(self, vecchio, gcmd):
        # OpenCreator ha una sola durata (bed_soak_minutes, nel cfg 30 s da
        # 50 C). Con il piatto da attesa_piatto_caldo_da in su (ASA/ABS) la
        # allunga a attesa_piatto_caldo_s, solo per questa chiamata.
        tc = self.printer.lookup_object('creator5_toolchanger', None)
        originale = getattr(tc, 'bed_soak_minutes', None)
        cambiata = False
        if originale is not None and 'MINUTES' not in \
                gcmd.get_command_parameters():
            bed = self.pheaters.heaters.get('heater_bed')
            if bed is not None:
                target = bed.get_temp(self._ora())[1]
                if target >= self.valori['attesa_piatto_caldo_da']:
                    tc.bed_soak_minutes = max(
                        originale, self.valori['attesa_piatto_caldo_s'] / 60.)
                    cambiata = True
        try:
            self._solo_tempo('attesa piatto')(vecchio, gcmd)
        finally:
            if cambiata:
                tc.bed_soak_minutes = originale

    def _solo_tempo(self, etichetta):
        def attorno(vecchio, gcmd):
            if not self.tempi:
                return vecchio(gcmd)
            self._attendi_movimenti()
            inizio = self._ora()
            vecchio(gcmd)
            self._attendi_movimenti()
            self._registra_tempo(etichetta, self._ora() - inizio)
        return attorno

    # ------------------------------------------------------------------
    # Limite ugelli in riscaldamento (stock e Reforge ce l'hanno, Kalico no)
    # ------------------------------------------------------------------
    def _in_riscaldamento(self, escluso=None):
        ora = self._ora()
        n = 0
        for nome in EXTRUDERS:
            h = self.pheaters.heaters.get(nome)
            if h is None or h is escluso:
                continue
            temp, target = h.get_temp(ora)
            if target > 0. and temp < target - self.banda:
                n += 1
        return n

    def _set_temperature(self, heater, temp, wait=False, *args, **kwargs):
        # Kalico dal 03/12/2026 passa anche gcmd (set_temperature(heater, temp,
        # wait, gcmd)): tutto quello che arriva in piu' va passato com'e'.
        def orig(t, w):
            return self.orig_set_temperature(heater, t, w, *args, **kwargs)
        nome = heater.get_name()
        if nome not in EXTRUDERS:
            return orig(temp, wait)
        temp = self._temp_preriscaldo(nome, temp)
        temp = self._temp_attesa(heater, temp)
        # Un nuovo comando sostituisce quello in coda per lo stesso ugello
        self.in_coda.pop(nome, None)
        attuale, _ = heater.get_temp(self._ora())
        if (temp <= 0. or temp <= attuale + self.banda
                or self._in_riscaldamento(escluso=heater) < self.max_ugelli):
            return orig(temp, wait)
        if temp < heater.min_temp or temp > heater.max_temp:
            # Lascia dare l'errore di fuori range a Klipper
            return orig(temp, wait)
        toolhead = self.printer.lookup_object('toolhead')
        toolhead.register_lookahead_callback(lambda pt: None)
        self.in_coda[nome] = (heater, temp)
        self._info('testina %d in coda a %.0f C: %d ugelli gia\' in riscaldamento'
                   % (tool_of(nome) + 1, temp, self.max_ugelli))
        if wait:
            ora = self._ora()
            while nome in self.in_coda:
                if self.printer.is_shutdown():
                    return
                ora = self.reactor.pause(ora + .5)
            if heater.target_temp == temp:
                orig(temp, True)

    def _tick_coda(self, eventtime):
        if self.in_coda and not self.printer.is_shutdown():
            for nome, (heater, temp) in list(self.in_coda.items()):
                if self._in_riscaldamento(escluso=heater) >= self.max_ugelli:
                    break
                del self.in_coda[nome]
                heater.set_temp(temp)
                self._info('testina %d parte a %.0f C' % (tool_of(nome) + 1, temp))
        return eventtime + .5

    # ------------------------------------------------------------------
    # Guardia camera (caso E0077: ASA, camera 65 -> 57 C, stanza fredda)
    # ------------------------------------------------------------------
    def _isteresi_camera(self):
        cf = self.printer.lookup_object('configfile')
        impostazioni = cf.get_status(self._ora()).get('settings', {})
        sez = impostazioni.get('verify_heater ' + self.camera_nome, {})
        return float(sez.get('hysteresis', 5.))

    def _tick_camera(self, eventtime):
        try:
            self._controlla_camera(eventtime)
        except Exception:
            logging.exception('rc_turbo: guardia camera')
        return eventtime + 1.

    def _controlla_camera(self, ora):
        h = self.pheaters.heaters.get(self.camera_nome) if self.pheaters \
            else None
        if h is None or self.printer.is_shutdown():
            return
        c = self.camera
        temp, target = h.get_temp(ora)
        c['storia'].append((ora, temp))
        if target != c['ultimo_target']:
            # Target cambiato da altri (slicer, schermo): si riparte da capo
            c.update(target_originale=None, raggiunto=False, sotto_da=None,
                     avvisato_minimo=False)
            c['ultimo_target'] = target
        if target <= 0.:
            return
        isteresi = self._isteresi_camera()
        if temp >= target - isteresi:
            c['raggiunto'] = True
        potenza = getattr(h, 'last_pwm_value', 0.)
        saturo = potenza >= self.camera_saturo * h.get_max_power()
        # Interviene solo dopo aver raggiunto il target: in salita il
        # riscaldatore e' al massimo per natura.
        if not (c['raggiunto'] and saturo
                and temp < target - isteresi + self.camera_anticipo):
            c['sotto_da'] = None
            return
        if c['sotto_da'] is None:
            c['sotto_da'] = ora
        if ora - c['sotto_da'] < self.camera_conferma:
            return
        # Calo lento = stanza fredda; calo rapido = possibile guasto
        # (sonda staccata): in quel caso decide verify_heater.
        vecchi = [t for (s, t) in c['storia'] if ora - s >= 60.]
        if not vecchi or vecchi[-1] - temp > self.camera_calo_max:
            return
        originale = c['target_originale'] or target
        nuovo = math.floor(temp + isteresi - 2.)
        nuovo = max(nuovo, originale - self.camera_riduzione_max)
        if nuovo < self.camera_minimo or nuovo >= target:
            if not c['avvisato_minimo']:
                c['avvisato_minimo'] = True
                self._info('camera a %.1f C con riscaldatore al massimo: '
                           'limite di riduzione raggiunto, decide la '
                           'protezione. Chiudi gli sportelli.' % temp)
            return
        h.set_temp(nuovo)
        c['target_originale'] = originale
        c['ultimo_target'] = nuovo
        c['sotto_da'] = None
        self._info('camera a %.1f C con riscaldatore al massimo: target '
                   '%.0f -> %.0f C per evitare il blocco (originale %.0f C).'
                   ' Chiudi gli sportelli.' % (temp, target, nuovo,
                                               originale))

    # ------------------------------------------------------------------
    # Partenza stampa, cambi testina, fine stampa
    # ------------------------------------------------------------------
    def _parametri(self, gcmd):
        out = {}
        for k, v in gcmd.get_command_parameters().items():
            out[k.upper()] = str(v).strip().strip('"\'')
        return out

    def _elenco(self, testo):
        return sorted({int(x) for x in testo.split(',')
                       if x.strip() in ('0', '1', '2', '3')})

    def _coda_file(self):
        sd = self.printer.lookup_object('virtual_sdcard', None)
        percorso = sd.file_path() if sd is not None else None
        if not percorso:
            return ''
        try:
            with open(percorso, 'rb') as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - CODA_FILE))
                return f.read().decode('utf-8', 'replace')
        except OSError:
            return ''

    def _corsie(self):
        """Testina fisica -> corsia AFC: nome, colore, materiale, mappa."""
        out = {}
        afc = self.printer.lookup_object('AFC', None)
        if afc is None:
            return out
        ora = self._ora()
        try:
            corsie = afc.get_status(ora).get('lanes', [])
        except Exception:
            return out
        if not isinstance(corsie, (list, tuple)):
            return out
        for nome in corsie:
            for prefisso in ('AFC_lane ', 'AFC_stepper '):
                obj = self.printer.lookup_object(prefisso + nome, None)
                if obj is None:
                    continue
                try:
                    st = obj.get_status(ora)
                except Exception:
                    continue
                if not isinstance(st, dict):
                    continue
                estrusore = str(st.get('extruder') or '')
                if estrusore[-1:] not in ('0', '1', '2', '3'):
                    continue
                mappa = st.get('map')
                mappa = [mappa] if isinstance(mappa, str) else list(mappa or [])
                out[int(estrusore[-1:])] = {
                    'nome': nome, 'mappa': mappa,
                    'colore': str(st.get('color') or ''),
                    'materiale': str(st.get('material') or '').upper()}
                break
        return out

    def _teste_mappate(self, corsie=None):
        # Come C5_PRINT_START di OpenCreator: per ogni Tn del file la testina
        # fisica che lo stampa secondo la mappa di AFC (SET_MAP). Senza AFC o
        # senza mappa: Tn -> testina n.
        teste = list(range(4))
        if corsie is None:
            corsie = self._corsie()
        for testa, c in corsie.items():
            for n in range(4):
                if 'T%d' % n in c['mappa']:
                    teste[n] = testa
        return teste

    def _materiali_per_testina(self, materiali):
        # Il file numera i materiali per Tn; il plugin li usa per testina
        # fisica: con la mappa attiva vanno spostati.
        teste = self._teste_mappate()
        if teste == list(range(4)) or not materiali:
            return materiali
        fisici = [''] * max(4, len(materiali))
        for n, m in enumerate(materiali):
            h = teste[n] if n < 4 else n
            fisici[h] = m
        if teste != list(range(4)):
            self._info('mappa testine: %s' % ', '.join(
                'T%d->testina %d' % (n + 1, teste[n] + 1)
                for n in range(min(4, len(materiali))) if teste[n] != n))
        return fisici

    def _torre_dal_file(self):
        testo = self._coda_file()
        self.area_file = area_da_testo(testo) if testo else None
        self.materiali_file = self._materiali_per_testina(
            materiali_da_testo(testo))
        torre = torre_da_testo(testo) if testo else None
        if torre:
            sd = self.printer.lookup_object('virtual_sdcard', None)
            percorso = sd.file_path() if sd is not None else None
            vera = file_ha_torre(percorso) if percorso else None
            if vera is not None:
                torre = vera
        return torre

    def _temp_attesa(self, heater, temp):
        # In stampa Orca mette le testine posate a (stampa - 80 C): il PETG
        # a 175 e l'ASA a 190 colano nel dock. Qui al massimo la temperatura
        # di attesa del materiale. Solo per abbassare, solo testine non
        # montate, mai durante la partenza (ci pensa OpenCreator).
        if (not self.attesa_materiali or self.in_partenza or temp <= 0.
                or self._stato_stampa() != 'printing'):
            return temp
        # Orca manda l'attesa ("cooldown") poco PRIMA del cambio, quando la
        # testina e' ancora montata: per questo non si guarda quale e'
        # montata, ma serve una stampa a piu' testine e un valore di attesa
        # (almeno 30 C sotto la temperatura di stampa).
        if len(self.usate_stampa) < 2:
            return temp
        tool = tool_of(heater.get_name())
        if tool >= len(self.materiali_file):
            return temp
        materiale = self.materiali_file[tool]
        stampa = (self.temp_testine.get(tool, 0.)
                  or self.materiali.get(materiale, 0.))
        if not stampa or temp > stampa - 30.:
            return temp
        limite = self.temp_attesa.get(materiale)
        if limite is None or temp <= limite:
            return temp
        return limite

    def _torre(self):
        if self.torre_forzata is not None:
            return self.torre_forzata
        return bool(self.torre_file)

    def _attorno_partenza(self, vecchio, gcmd):
        p = self._parametri(gcmd)
        tool = int(p.get('TOOL', '0') or 0)
        hotend = float(p.get('HOTEND', '0') or 0)
        try:
            self.piatto_stampa = float(p.get('BED', '0') or 0)
        except ValueError:
            self.piatto_stampa = 0.
        self.temp_testine = {}
        self.mesh_pulita = False
        self.ripresa = 0.
        self.riprese_fatte = 0
        self.ripresa_armata = False
        self.ripresa_mobile = 0.
        self.riprese_perse = 0
        self.rampa_vista = False
        self.m400_sospeso = False
        self.ritrazione_mobile = 0.
        self.ritrazioni_mobili = 0
        self.mosse_riportate = 0
        self.mesh_fatta = False
        for i in range(4):
            try:
                self.temp_testine[i] = float(p.get('HOTEND%d' % i, hotend))
            except ValueError:
                self.temp_testine[i] = hotend
        scelte = self._elenco(p.get('TOOLS', str(tool)))
        usate = self._elenco(p.get('USED_TOOLS', ''))
        self.torre_file = self._torre_dal_file()
        self.torre_forzata = None
        self.usate_stampa = set(usate) | set(scelte) | {tool}
        self._promemoria_taratura(self.usate_stampa)
        self.pronte = set()
        self.ultima_testina = None
        self.fasi = []
        self.cambi = []
        self._attendi_movimenti()
        self.inizio_stampa = inizio = self._ora()
        self.in_partenza = True
        if self.spurgo_prima_presa and len(set(usate) | {tool}) > 1:
            self._info('stampa a %d colori, torre di spurgo %s%s' % (
                len(set(usate) | {tool}),
                {True: 'attiva', False: 'spenta', None: 'non indicata'}[
                    self.torre_file],
                '' if self.torre_file else
                ': le altre testine spurgano nello scivolo alla prima presa'))
        try:
            vecchio(gcmd)
            self._attendi_movimenti()
        finally:
            self.in_partenza = False
        self.pronte = {tool}
        self.ultima_testina = tool
        if self._interruttore('purge') or self._interruttore(
                'flow_calibration'):
            self.pronte |= set(scelte)
        if (self._interruttore('purge_line')
                and self._interruttore('purge_line_all_tools')):
            self.pronte |= set(scelte) | set(usate)
        if self.tempi and self._stato_stampa() == 'printing':
            totale = self._ora() - inizio
            dettaglio = ', '.join('%s %s' % (f, self._durata(s))
                                  for f, s in self.fasi)
            self._registra_tempo('preparazione totale', totale)
            if dettaglio:
                self._info('[tempi] dettaglio: ' + dettaglio)

    def _temp_stampa(self, tool):
        temp = self.temp_testine.get(tool, 0.)
        if temp > 0.:
            return temp
        h = self.pheaters.heaters.get(heater_of(tool)) if self.pheaters \
            else None
        if h is not None and h.target_temp >= 170.:
            return h.target_temp
        return max(self.temp_testine.values() or [220.]) or 220.

    def _alza_prima_del_cambio(self):
        alza = self.sollevamento_cambio_mm
        if alza <= 0.:
            return
        th = self.printer.lookup_object('toolhead', None)
        if th is None:
            return
        try:
            st = th.get_status(self._ora())
            pos = th.get_position()
            z = pos[2]
            z_max = st['axis_maximum'][2]
            x_max = st['axis_maximum'][0]
        except Exception:
            return
        alza = min(alza, z_max - 1. - z)
        if alza <= 0.05:
            return
        # Fin sulla corsia dei dock (approach_x di OpenCreator, X250): le
        # attese di OpenCreator prima dello sgancio (M400, sensori) cadono
        # li', fuori dalla torre. Il pezzo sotto non e' mai piu' alto dello
        # strato in corso, e si passa 2 mm sopra.
        dx = self.sollevamento_cambio_dx
        if self.sollevamento_fino_ai_dock:
            tc = self.printer.lookup_object('creator5_toolchanger', None)
            corsia = getattr(tc, 'approach_x', None)
            if isinstance(corsia, (int, float)):
                dx = max(dx, corsia - pos[0])
        dx = max(0., min(dx, x_max - 1. - pos[0]))
        # Dentro il cambio di AFC (dopo save_pos): restore_pos rimette X, Y
        # e Z salvate, quindi qui basta salire spostandosi verso i dock: in
        # diagonale l'ugello non si ferma mai sopra la torre.
        if dx > 0.5:
            mossa = 'G1 X%.2f Z%.2f F%d' % (
                dx, alza, 18000 if dx > 20. else 6000)
        else:
            mossa = 'G1 Z%.2f F600' % alza
        self.gcode.run_script_from_command(
            'SAVE_GCODE_STATE NAME=rc_alza_cambio\n'
            'G91\n'
            '%s\n'
            'RESTORE_GCODE_STATE NAME=rc_alza_cambio MOVE=0' % mossa)

    def _scalda_al_dock(self, tool):
        # Dopo la presa, prima che AFC riporti la testina alla torre: se deve
        # ancora scaldarsi aspetta qui, vicino al dock, cosi' l'M109 di Orca
        # sopra la torre passa subito e non cola li'.
        if not self.scalda_al_dock or tool is None or not 0 <= tool < 4:
            return
        nome = EXTRUDERS[tool]
        h = self.pheaters.heaters.get(nome)
        if h is None:
            return
        temp, target = h.get_temp(self._ora())
        if target < 170. or temp >= target - 3.:
            return
        self._info('testina %d: finisce di scaldarsi al dock (%.0f -> %.0f C)'
                   % (tool + 1, temp, target))
        self.gcode.run_script_from_command(
            'TEMPERATURE_WAIT SENSOR=%s MINIMUM=%.1f' % (nome, target - 3.))

    def _attorno_cambio(self, vecchio, gcmd):
        tool = gcmd.get_int('T', None)
        in_stampa = (self._stato_stampa() == 'printing'
                     and not self.in_partenza and not self.in_cambio)
        # OpenCreator richiama anche la testina gia' montata (inizio stampa,
        # primo layer): non e' un cambio, niente tempo ne' spurgo.
        stessa = tool is not None and tool == self.ultima_testina
        # Prima la salita (in movimento), poi l'eventuale attesa per i tempi:
        # cosi' ci si ferma gia' alzati e spostati, non sopra la torre.
        if in_stampa and tool is not None and not stessa:
            self._alza_prima_del_cambio()
        self._chiudi_ritrazione()
        if in_stampa and self.tempi:
            self._attendi_movimenti()
        inizio = self._ora()
        self.rampa_vista = False
        vecchio(gcmd)
        self.rampa_vista = False
        if in_stampa and tool is not None and not stessa and self._torre():
            self._scalda_al_dock(tool)
        if tool is not None:
            self.ultima_testina = tool
        self.ripresa = 0.
        self.ripresa_armata = False
        self._ripresa_mobile_persa()
        if not in_stampa or tool is None or stessa:
            return
        if self.ripresa_cambio and self._torre():
            self.ripresa = self._extra_ripresa(tool)
            self.ripresa_armata = bool(self.ripresa) or self.ripresa_in_movimento
        if self.tempi:
            self._attendi_movimenti()
            durata = self._ora() - inizio
            self.cambi.append(durata)
            self._registra_tempo('cambio testina %d' % (tool + 1), durata)
        if not self.spurgo_prima_presa:
            return
        # Con la torre attiva la innesca la torre (anche alla prima presa);
        # senza torre si spurga nello scivolo come riserva.
        if self._torre():
            lunghezza, motivo = 0., 'torre attiva'
            self._pulisci_dopo_cambio(tool)
        elif tool not in self.pronte:
            lunghezza, motivo = self.valori['spurgo_prima_mm'], \
                'prima presa senza torre'
        else:
            lunghezza, motivo = self.valori['spurgo_cambio_mm'], 'senza torre'
        self.pronte.add(tool)
        if lunghezza <= 0.:
            return
        gm = self.printer.lookup_object('gcode_move', None)
        z = gm.get_status(self._ora())['gcode_position'][2] if gm else 0.
        pulisci = z <= self.spurgo_pulizia_z_max
        if pulisci:
            dopo = '+ pulizia'
        else:
            dopo = '(niente silicone: Z %.0f > %.0f)' % (
                z, self.spurgo_pulizia_z_max)
        self._info('testina %d %s: spurgo %.0f mm %s' % (
            tool + 1, motivo, lunghezza, dopo))
        self.in_cambio = True
        inizio = self._ora()
        try:
            self.gcode.run_script_from_command(
                '_RC_SPURGO_CAMBIO T=%d LENGTH=%.1f TEMP=%.1f PULISCI=%d'
                % (tool, lunghezza, self._temp_stampa(tool), int(pulisci)))
            self._attendi_movimenti()
        finally:
            self.in_cambio = False
        # Lo spurgo lascia il filamento ritratto: lo rimette la prima ripresa
        # di Orca, gia' sul pezzo (niente goccia nel viaggio di ritorno)
        # Il meno (PLA -0,8) e' per la ripresa da ferma sulla torre dopo il
        # dock; qui lo spurgo ha gia' riempito l'ugello: solo i mm in piu'.
        self.ripresa = self.spurgo_recupero_mm + max(
            0., self._extra_ripresa(tool))
        self.ripresa_armata = bool(self.ripresa)
        if self.tempi:
            self._registra_tempo('spurgo testina %d (%s)' % (tool + 1, motivo),
                                 self._ora() - inizio)

    def _extra_ripresa(self, tool):
        if tool >= len(self.materiali_file):
            return 0.
        return self.ripresa_extra.get(self.materiali_file[tool], 0.)

    def _in_stampa_con_torre(self):
        return (self._stato_stampa() == 'printing' and not self.in_partenza
                and not self.in_cambio and self._torre())

    def _attorno_pa(self, vecchio, gcmd):
        vecchio(gcmd)
        # Orca mette il PA a 0 all'inizio della rampa della testina che lascia
        # la torre: il prossimo M400 e' quello di fine spurgo.
        p = gcmd.get_command_parameters()
        try:
            zero = 'EXTRUDER' not in p and float(p.get('ADVANCE', '1')) == 0.
        except ValueError:
            zero = False
        if zero and self._in_stampa_con_torre():
            self.rampa_vista = True

    def _attorno_m400(self, vecchio, gcmd):
        if self.rampa_vista and self._in_stampa_con_torre():
            # si decide al prossimo G1: se e' la ritrazione del cambio non si
            # ferma, altrimenti si aspetta li' come avrebbe fatto l'M400
            self.rampa_vista = False
            self.m400_sospeso = True
            return
        return vecchio(gcmd)

    def _chiudi_ritrazione(self):
        # Prima del cambio (o di qualunque altra estrusione): quello che resta
        # da ritrarre si fa ora, l'ugello e' gia' sollevato.
        if self.m400_sospeso:
            self.m400_sospeso = False
            self._attendi_movimenti()
        resto, self.ritrazione_mobile = self.ritrazione_mobile, 0.
        if resto > 1e-4:
            self.gcode.run_script_from_command(
                'SAVE_GCODE_STATE NAME=rc_ritrai\n'
                'G1 E-%.4f F1800\n'
                'RESTORE_GCODE_STATE NAME=rc_ritrai MOVE=0' % resto)

    def _distanza_xy(self, gm, p):
        try:
            st = gm.get_status(self._ora())['gcode_position']
            x0, y0 = st[0], st[1]
            assoluta = getattr(gm, 'absolute_coord', True)
            dx = float(p.get('X', x0 if assoluta else 0.))
            dy = float(p.get('Y', y0 if assoluta else 0.))
            if assoluta:
                dx, dy = dx - x0, dy - y0
            return math.hypot(dx, dy)
        except Exception:
            return 0.

    def _ritrazione_g1(self, vecchio, gcmd, p):
        """True se il G1 e' gia' stato eseguito qui."""
        gm = self.printer.lookup_object('gcode_move', None)
        relativa = (gm is not None
                    and getattr(gm, 'absolute_extrude', True) is False)
        try:
            e = float(p['E']) if 'E' in p else None
        except ValueError:
            e = None
        solo_e = not any(k in p for k in ('X', 'Y', 'Z'))
        if self.m400_sospeso:
            self.m400_sospeso = False
            if e is not None and e <= -1.5 and solo_e and relativa:
                # la ritrazione del cambio: niente fermata, la si fa
                # sui movimenti che seguono
                self.ritrazione_mobile = -e
                self.ritrazioni_mobili += 1
                del p['E']    # resta l'F
                vecchio(gcmd)
                return True
            self._attendi_movimenti()
            return False
        # ritrazione in movimento in corso
        if e is not None:
            self._chiudi_ritrazione()
            return False
        if 'X' in p or 'Y' in p:
            dist = self._distanza_xy(gm, p)
            if dist > 0.:
                r = min(self.ritrazione_mobile, self.ritrazione_per_mm * dist)
                self.ritrazione_mobile -= r
                if self.ritrazione_mobile < 1e-4:
                    self.ritrazione_mobile = 0.
                p['E'] = '%.5f' % -r
        return False

    def _riporta_sul_piatto(self, p):
        # Solo spostamenti (niente E) in stampa, in coordinate assolute, che
        # finirebbero FUORI DALLA MACCHINA (Klipper fermerebbe la stampa) e
        # che tolto lo spostamento del piatto di Orca tornano sul piatto.
        # Tutto il resto passa com'e'.
        if (self._stato_stampa() != 'printing' or self.in_partenza
                or self.in_cambio):
            return
        gm = self.printer.lookup_object('gcode_move', None)
        th = self.printer.lookup_object('toolhead', None)
        if gm is None or th is None or getattr(gm, 'absolute_coord', True) is not True:
            return
        ora = self._ora()
        try:
            sg = gm.get_status(ora)
            st = th.get_status(ora)
            pos, gpos = sg['position'], sg['gcode_position']
            amin, amax = st['axis_minimum'], st['axis_maximum']
        except Exception:
            return
        nuovi, fuori = {}, False
        for i, asse in enumerate('XY'):
            if asse not in p:
                continue
            try:
                v = float(p[asse])
            except ValueError:
                return
            scarto = pos[i] - gpos[i]
            if amin[i] <= v + scarto <= amax[i]:
                continue
            fuori = True
            n = riporta_coordinata(v, self.area_file[i], self.area_file[i + 2])
            if n is None or not amin[i] <= n + scarto <= amax[i]:
                return  # non e' il difetto di Orca: decide Klipper
            nuovi[asse] = n
        if not fuori:
            return
        prima = ' '.join('%s%s' % (k, p[k]) for k in sorted(nuovi))
        for asse, n in nuovi.items():
            p[asse] = '%.3f' % n
        self.mosse_riportate += 1
        if self.mosse_riportate == 1:
            self._info('mossa di cambio fuori dalla macchina (Orca, progetto a '
                       'piu\' piatti): %s -> %s. Corrette anche le prossime; '
                       'il numero in RC_STATO' % (prima, ' '.join(
                           '%s%s' % (k, p[k]) for k in sorted(nuovi))))

    def _ripresa_mobile_persa(self):
        if self.ripresa_mobile > 0.:
            self.riprese_perse += 1
            logging.info('rc_turbo: ripresa in movimento non finita, '
                         'restavano %.2f mm', self.ripresa_mobile)
        self.ripresa_mobile = 0.

    def _attorno_g1(self, vecchio, gcmd):
        # Il primo movimento con E dopo un cambio: se e' la ripresa di Orca
        # (solo E, positiva, estrusione relativa) aggiunge/toglie i mm del
        # materiale. Con la torre non la fa da ferma: la distribuisce sulle
        # righe di spurgo che seguono. Qualunque altro movimento con E annulla
        # senza toccare niente.
        p = gcmd.get_command_parameters()
        if (self.area_file is not None and 'E' not in p
                and ('X' in p or 'Y' in p)):
            self._riporta_sul_piatto(p)
        if self.m400_sospeso or self.ritrazione_mobile:
            fatto = self._ritrazione_g1(vecchio, gcmd, p)
            if fatto:
                return
        if 'E' not in p or not (self.ripresa_armata or self.ripresa_mobile):
            return vecchio(gcmd)
        try:
            e = float(p['E'])
        except ValueError:
            e = 0.
        solo_e = not any(k in p for k in ('X', 'Y', 'Z'))
        gm = self.printer.lookup_object('gcode_move', None)
        relativa = (gm is not None
                    and getattr(gm, 'absolute_extrude', True) is False)
        if self.ripresa_armata:
            if solo_e and e < 0.:
                # ritrazione prima della ripresa: si aspetta la ripresa
                return vecchio(gcmd)
            extra, self.ripresa = self.ripresa, 0.
            self.ripresa_armata = False
            if not (e > 0. and solo_e and relativa):
                return vecchio(gcmd)
            totale = max(0., e + extra)
            self.riprese_fatte += 1
            if self.ripresa_in_movimento and self._torre():
                self.ripresa_mobile = totale
                del p['E']     # resta l'F: e' la velocita' delle righe dopo
                return vecchio(gcmd)
            p['E'] = '%.5f' % totale
            return vecchio(gcmd)
        # ripresa in movimento in corso
        if e < 0. or not relativa:
            # ritrazione (si lascia la torre) o estrusione assoluta: basta
            self._ripresa_mobile_persa()
            return vecchio(gcmd)
        if e > 0. and ('X' in p or 'Y' in p):
            dist = self._distanza_xy(gm, p)
            if dist > 0.:
                aggiunta = min(self.ripresa_mobile,
                               self.ripresa_per_mm * dist)
                self.ripresa_mobile -= aggiunta
                if self.ripresa_mobile < 1e-4:
                    self.ripresa_mobile = 0.
                p['E'] = '%.5f' % (e + aggiunta)
        return vecchio(gcmd)

    def _pulisci_dopo_cambio(self, tool):
        # La testina posata nel dock, mentre Orca la preriscalda, fa una goccia
        # sull'ugello: senza pulizia cade sul piatto o sul pezzo andando alla
        # torre. Con pulizia_cambio: passata sul silicone prima della torre.
        if not self.pulizia_cambio:
            return
        z = self.printer.lookup_object('gcode_move').get_status(
            self._ora())['gcode_position'][2]
        if z > self.pulizia_cambio_z_max:
            return
        self.in_cambio = True
        inizio = self._ora()
        try:
            self.gcode.run_script_from_command('_RC_PULIZIA_CAMBIO')
            self._attendi_movimenti()
        finally:
            self.in_cambio = False
        if self.tempi:
            self._registra_tempo('pulizia testina %d' % (tool + 1),
                                 self._ora() - inizio)

    def _attorno_fine(self, vecchio, gcmd):
        self.ripresa = 0.
        if self.inizio_stampa is not None and self.usate_stampa:
            stats = self.printer.lookup_object('print_stats', None)
            durata = 0.
            if stats is not None:
                durata = stats.get_status(self._ora()).get(
                    'print_duration', 0.) or 0.
            self._aggiungi_ore(self.usate_stampa, durata)
            self.usate_stampa = set()
        vecchio(gcmd)
        if self.tempi and self.inizio_stampa is not None:
            if self.cambi:
                self._info('[tempi] %d cambi testina, media %s, totale %s'
                           % (len(self.cambi),
                              self._durata(sum(self.cambi) / len(self.cambi)),
                              self._durata(sum(self.cambi))))
            self._registra_tempo('stampa completa',
                                 self._ora() - self.inizio_stampa)
        self.inizio_stampa = None
        self.pronte = set()
        self.torre_forzata = None

    def _attorno_mesh_pulita(self, vecchio, gcmd):
        vecchio(gcmd)
        if self.in_partenza:
            self.mesh_pulita = True

    def _attorno_controllo_partenza(self, vecchio, gcmd):
        # OpenCreator con il livellamento spento carica 'default' solo se
        # esiste: con solo le mesh rc_base_<temp> non caricherebbe niente e la
        # stampa (linea di innesco compresa) partirebbe senza compensazione.
        # Il controllo dopo BED_MESH_CLEAR e' il primo punto utile: se a quel
        # punto non c'e' una mesh attiva, si carica quella salvata.
        vecchio(gcmd)
        if not (self.riserva_mesh and self.in_partenza and self.mesh_pulita):
            return
        self.mesh_pulita = False
        bm = self.printer.lookup_object('bed_mesh', None)
        if bm is None:
            return
        stato = bm.get_status(self._ora())
        if stato.get('profile_name'):
            return
        scelto = scegli_profilo(stato.get('profiles', {}), self.mesh_riserva,
                                getattr(self, 'piatto_stampa', 0.))
        if scelto is None:
            self._info('ATTENZIONE: livellamento spento e nessuna mesh salvata:'
                       ' stampa senza compensazione del piatto')
            return
        self._info('livellamento spento: carico la mesh salvata "%s"' % scelto)
        self.gcode.run_script_from_command('BED_MESH_PROFILE LOAD=%s' % scelto)

    def _attorno_profilo_mesh(self, vecchio, gcmd):
        if (self.riserva_mesh and self.in_partenza
                and gcmd.get('LOAD', '') == 'default'):
            bm = self.printer.lookup_object('bed_mesh', None)
            profili = bm.get_status(self._ora()).get('profiles', {}) \
                if bm is not None else {}
            scelto = scegli_profilo(profili, self.mesh_riserva,
                                    getattr(self, 'piatto_stampa', 0.))
            if scelto is not None:
                self._info('livellamento spento: carico la mesh salvata "%s"'
                           % scelto)
                self.gcode.run_script_from_command(
                    'BED_MESH_PROFILE LOAD=%s' % scelto)
                return
            self._info('mesh base "%s" assente: carico "default"'
                       % self.mesh_riserva)
        return vecchio(gcmd)

    def _attorno_carico_oc(self, vecchio, gcmd):
        # "Load" della pagina bobine (AFC -> CHANGE_TOOL -> C5_LOAD_FILAMENT
        # TOOL=n): fuori stampa e per una sola testina passa dal nostro carico.
        p = self._parametri(gcmd)
        tool = p.get('TOOL', '')
        if (not self.carico or 'TOOLS' in p or tool not in ('0', '1', '2', '3')
                or self._stato_stampa() in ('printing', 'paused')):
            return vecchio(gcmd)
        cmd = 'RC_CARICA TOOL=%s' % tool
        if 'TEMP' in p:
            cmd += ' TEMP=%s' % p['TEMP']
        self.gcode.run_script_from_command(cmd)

    def cmd_torre(self, gcmd):
        valore = gcmd.get('ATTIVA', '').strip().upper()
        if valore in ('1', '0'):
            self.torre_forzata = valore == '1'
        elif valore == 'AUTO':
            self.torre_forzata = None
        elif valore:
            raise gcmd.error('ATTIVA deve essere 1, 0 o AUTO')
        gcmd.respond_info('Torre di spurgo: %s (file: %s, forzata: %s)' % (
            'attiva' if self._torre() else 'spenta', self.torre_file,
            self.torre_forzata))

    # ------------------------------------------------------------------
    # Filamento
    # ------------------------------------------------------------------
    def _sensore(self, tool):
        for nome in ('filament_switch_sensor extruder%d_tool_start' % tool,
                     'filament_switch_sensor %s_tool_start'
                     % heater_of(tool)):
            obj = self.printer.lookup_object(nome, None)
            if obj is not None:
                return obj
        return None

    def _filamento(self, tool):
        sensore = self._sensore(tool)
        if sensore is None:
            raise self.printer.command_error(
                'Sensore filamento della testina %d non trovato' % (tool + 1))
        return bool(sensore.get_status(self._ora()).get('filament_detected'))

    def cmd_attendi_filamento(self, gcmd):
        tool = gcmd.get_int('T', minval=0, maxval=3)
        attesa = gcmd.get_float('TIMEOUT', self.valori['carico_attesa_s'],
                                minval=1.)
        if self._filamento(tool):
            return
        gcmd.respond_info('Inserisci il filamento nella testina %d (attendo %d s)'
                          % (tool + 1, attesa))
        ora = self._ora()
        fine = ora + attesa
        while not self._filamento(tool):
            if self.printer.is_shutdown():
                return
            if ora >= fine:
                self.gcode.run_script_from_command(
                    '_RC_CARICA_ANNULLA T=%d' % tool)
                raise gcmd.error('testina %d: nessun filamento entro %d s, carico '
                                 'annullato' % (tool + 1, attesa))
            ora = self.reactor.pause(ora + .5)
        # Lascia il tempo di spingere il filamento fino agli ingranaggi
        ritardo = self.valori['carico_inserimento_s']
        gcmd.respond_info('testina %d: filamento rilevato, parto tra %.0f s'
                          % (tool + 1, ritardo))
        self.reactor.pause(self._ora() + ritardo)

    def cmd_verifica_filamento(self, gcmd):
        tool = gcmd.get_int('T', minval=0, maxval=3)
        if self._filamento(tool):
            gcmd.respond_info('testina %d caricato: il sensore vede il filamento'
                              % (tool + 1))
        else:
            raise gcmd.error('testina %d: dopo il carico il sensore non vede il '
                             'filamento' % (tool + 1))

    def cmd_attesa(self, gcmd):
        secondi = gcmd.get_float('SECONDI', minval=0., maxval=3600.)
        motivo = gcmd.get('MOTIVO', 'attesa')
        if secondi <= 0.:
            return
        self._attendi_movimenti()
        ora = self._ora()
        fine = ora + secondi
        prossimo = ora
        while ora < fine:
            if self.printer.is_shutdown():
                return
            if ora >= prossimo:
                gcmd.respond_info('%s: mancano %s' % (
                    motivo, self._durata(fine - ora)))
                prossimo = ora + 30.
            ora = self.reactor.pause(min(fine, ora + 1.))

    # ------------------------------------------------------------------
    # Z offset per temperatura del piatto
    # ------------------------------------------------------------------
    def _carica_tabella_z(self):
        try:
            with open(os.path.join(self.cartella, TABELLA_Z)) as f:
                dati = json.load(f)
        except (OSError, ValueError):
            return {}, {}
        try:
            piatto = {float(k): float(v)
                      for k, v in dati.get('piatto', {}).items()}
        except (ValueError, TypeError, AttributeError):
            piatto = {}
        ugello = {}
        for k, v in (dati.get('ugello') or {}).items():
            try:
                ugello[int(k)] = {
                    'riferimento': float(v['riferimento']),
                    'punti': {float(t): float(z)
                              for t, z in v['punti'].items()},
                    'data': v.get('data', ''),
                    'ore': float(v.get('ore', 0.))}
            except (ValueError, TypeError, KeyError, AttributeError):
                continue
        return piatto, ugello

    def _carica_ore(self):
        try:
            with open(os.path.join(self.cartella, FILE_ORE)) as f:
                return {int(k): float(v) for k, v in json.load(f).items()}
        except (OSError, ValueError, TypeError, AttributeError):
            return {}

    def _aggiungi_ore(self, testine, secondi):
        for t in testine:
            self.ore[t] = self.ore.get(t, 0.) + secondi / 3600.
        try:
            percorso = os.path.join(self.cartella, FILE_ORE)
            with open(percorso + '.tmp', 'w') as f:
                json.dump({str(k): round(v, 2)
                           for k, v in sorted(self.ore.items())}, f)
            os.replace(percorso + '.tmp', percorso)
        except OSError:
            logging.exception('rc_turbo: ore di stampa')

    def _promemoria_taratura(self, testine):
        if not self.promemoria_ore:
            return
        for t in sorted(testine):
            dati = self.tabella_ugello.get(t)
            if not dati:
                continue
            passate = self.ore.get(t, 0.) - dati.get('ore', 0.)
            if passate >= self.promemoria_ore:
                self._info('testina %d: %.0f ore di stampa dalla taratura ugello '
                           '(%s): conviene rifarla (TARA_UGELLO_%d)'
                           % (t + 1, passate, dati['data'], t + 1))

    def _salva_tabella_z(self):
        percorso = os.path.join(self.cartella, TABELLA_Z)
        dati = {'piatto': {('%g' % k): round(v, 4)
                           for k, v in sorted(self.tabella_z.items())},
                'ugello': {str(t): {
                    'riferimento': round(d['riferimento'], 4),
                    'punti': {('%g' % k): round(v, 4)
                              for k, v in sorted(d['punti'].items())},
                    'data': d['data'], 'ore': d.get('ore', 0.)}
                    for t, d in sorted(self.tabella_ugello.items())},
                'aggiornata': time.strftime('%Y-%m-%d %H:%M')}
        temporaneo = percorso + '.tmp'
        with open(temporaneo, 'w') as f:
            json.dump(dati, f, indent=2)
            f.write('\n')
        os.replace(temporaneo, percorso)

    def _tabella_valida(self):
        return self.tabella_z_piatto and len(self.tabella_z) >= 2

    def _punti_ugello(self, tool):
        """Tabella dell'ugello di TOOL se attiva e ancora valida."""
        if not self.tabella_z_ugello or tool is None:
            return None
        dati = self.tabella_ugello.get(tool)
        if not dati:
            return None
        tc = self.printer.lookup_object('creator5_toolchanger', None)
        attuale = tc.measurements[tool][2] if tc is not None else None
        if attuale is None or abs(attuale - dati['riferimento']) > 0.005:
            # Calibrazione offset rifatta dopo la taratura: tabella vecchia
            if tool not in self.avvisi_ugello:
                self.avvisi_ugello.add(tool)
                self._info('tabella ugello testina %d non valida (calibrazione '
                           'offset cambiata): uso la formula. Rifai '
                           'TARA_UGELLO_%d' % (tool + 1, tool + 1))
            return None
        return dati['punti']

    def _correzione_z(self, orig, hotend, coeff, bed, first_layer):
        ugello = self._punti_ugello(self.testina_z)
        extra = 0.
        if ugello:
            # coeff=0 toglie la stima (T - 120) x 0,00045 di OpenCreator
            coeff = 0.
            extra += interpola(ugello, hotend)
        if self.taratura is not None:
            # In taratura nessun termine del piatto: il baby-step lo misura
            return orig(hotend, coeff, 0., first_layer) + extra
        if self._tabella_valida():
            # bed=0 toglie il termine fisso di OpenCreator (-0,08 da 100 C)
            return orig(hotend, coeff, 0., first_layer) + extra + interpola(
                self.tabella_z, bed)
        if self.piatto_caldo_mm is not None:
            # bed=0 toglie il -0,08 di OpenCreator, al suo posto il nostro
            return orig(hotend, coeff, 0., first_layer) + extra + (
                self.piatto_caldo_mm if bed >= 100. else 0.)
        return orig(hotend, coeff, bed, first_layer) + extra

    def _attorno_z_testina(self, vecchio, gcmd):
        self.testina_z = gcmd.get_int('T', None)
        try:
            return vecchio(gcmd)
        finally:
            self.testina_z = None

    def _attorno_piano_z(self, vecchio, gcmd):
        # OpenCreator calcola le 4 testine in un colpo, senza dire quale:
        # con la tabella ugello attiva lo si chiama una testina alla volta.
        if not self.tabella_z_ugello or not self.tabella_ugello:
            return vecchio(gcmd)
        tc = self.printer.lookup_object('creator5_toolchanger')
        p = self._parametri(gcmd)
        comuni = {k: v for k, v in p.items() if not k.startswith('HOTEND')}
        risultato = [None] * 4
        for tool in range(4):
            chiave = 'HOTEND%d' % tool
            if chiave not in p:
                continue
            parametri = dict(comuni)
            parametri[chiave] = p[chiave]
            riga = 'C5_PRINT_Z_PLAN ' + ' '.join(
                '%s=%s' % kv for kv in sorted(parametri.items()))
            sub = self.gcode.create_gcode_command('C5_PRINT_Z_PLAN', riga,
                                                  parametri)
            self.testina_z = tool
            try:
                vecchio(sub)
            finally:
                self.testina_z = None
            risultato[tool] = tc.print_z_corrections[tool]
        tc.print_z_corrections = risultato

    def _toolchanger(self, gcmd):
        tc = self.printer.lookup_object('creator5_toolchanger', None)
        if tc is None or not hasattr(tc, 'z_adjustments'):
            raise gcmd.error('creator5_toolchanger non disponibile')
        return tc

    def cmd_tara_z(self, gcmd):
        if self._stato_stampa() in ('printing', 'paused'):
            raise gcmd.error('Non durante una stampa')
        if self.taratura is not None:
            raise gcmd.error('Taratura gia\' in corso: RC_TARA_Z_SALVA o '
                             'RC_TARA_Z_ANNULLA')
        temp = gcmd.get_float('TEMP', minval=0., maxval=130.)
        tool = gcmd.get_int('TOOL', 0, minval=0, maxval=3)
        hotend = gcmd.get_float('HOTEND', self.valori['tara_ugello'],
                                minval=170., maxval=300.)
        soak = gcmd.get_float('SOAK', self.valori['tara_soak_s'], minval=0.)
        tc = self._toolchanger(gcmd)
        tc._load_zoffset_json()
        self.taratura = {'temp': temp, 'tool': tool, 'hotend': hotend,
                         'adj_iniziale': tc.z_adjustments[tool]}
        try:
            self.gcode.run_script_from_command(
                '_RC_TARA_Z_ESEGUI TEMP=%.1f TOOL=%d HOTEND=%.1f SOAK=%.0f'
                % (temp, tool, hotend, soak))
        except Exception:
            self._ripristina_taratura(gcmd)
            raise

    def _ripristina_taratura(self, gcmd):
        dati, self.taratura = self.taratura, None
        if dati is None:
            return
        tc = self._toolchanger(gcmd)
        tc._load_zoffset_json()
        tool = dati['tool']
        if tc.z_adjustments[tool] != dati['adj_iniziale']:
            # Il baby-step della prova non deve restare come regolazione
            # della testina: OpenCreator lo aveva salvato in zoffset.json
            tc._write_z_adjustment(gcmd, tool, dati['adj_iniziale'])

    def cmd_tara_z_salva(self, gcmd):
        dati = self.taratura
        if dati is None:
            raise gcmd.error('Nessuna taratura in corso (RC_TARA_Z TEMP=...)')
        tc = self._toolchanger(gcmd)
        tool = dati['tool']
        base = tc.print_z_baseline[tool]
        if base is None:
            raise gcmd.error('Z della testina non applicato: rifai RC_TARA_Z')
        origine = self.printer.lookup_object('gcode_move').get_status(
            )['homing_origin'][2]
        valore = origine - (base + dati['adj_iniziale'])
        if not math.isfinite(valore) or abs(valore) > LIMITE_TABELLA:
            raise gcmd.error('Valore %+.3f mm anomalo (oltre %.2f mm): non '
                             'salvato, rifai la prova' % (valore,
                                                          LIMITE_TABELLA))
        self.tabella_z[round(dati['temp'])] = valore
        self._salva_tabella_z()
        self._ripristina_taratura(gcmd)
        gcmd.respond_info('Tabella Z: piatto %.0f C -> %+.3f mm salvato. '
                          'Punti: %s' % (dati['temp'], valore,
                                         self._testo_tabella()))
        self.gcode.run_script_from_command('_RC_TARA_Z_FINE')

    def cmd_tara_z_annulla(self, gcmd):
        attiva = self.taratura is not None
        self._ripristina_taratura(gcmd)
        if attiva:
            self.gcode.run_script_from_command('_RC_TARA_Z_FINE')
        gcmd.respond_info('Taratura Z annullata')

    def _testo_tabella(self):
        if not self.tabella_z:
            return 'vuota'
        return ', '.join('%g C %+.3f' % (k, v)
                         for k, v in sorted(self.tabella_z.items()))

    def _testo_ugello(self):
        if not self.tabella_ugello:
            return 'vuota'
        return '; '.join('testina %d %s (%s, %.0f ore fa)' % (t + 1, ', '.join(
            '%g C %+.3f' % kv for kv in sorted(d['punti'].items())),
            d['data'], self.ore.get(t, 0.) - d.get('ore', 0.))
            for t, d in sorted(self.tabella_ugello.items()))

    def cmd_tabella_z(self, gcmd):
        ugello = gcmd.get('CANCELLA_UGELLO', '').strip().upper().lstrip('T')
        if ugello:
            try:
                self.tabella_ugello.pop(int(ugello) - 1)
            except (ValueError, KeyError):
                raise gcmd.error('Nessuna tabella ugello per la testina %s' % ugello)
            self._salva_tabella_z()
        cancella = gcmd.get('CANCELLA', '').strip().upper()
        if cancella == 'TUTTO':
            self.tabella_z = {}
            self._salva_tabella_z()
        elif cancella:
            try:
                self.tabella_z.pop(float(cancella))
            except (ValueError, KeyError):
                raise gcmd.error('Nessun punto a %s C' % cancella)
            self._salva_tabella_z()
        stato = ('in uso' if self._tabella_valida() else
                 'non in uso (servono almeno 2 punti e tabella_z_piatto: '
                 'True): vale la formula di OpenCreator')
        gcmd.respond_info('Tabella Z piatto: %s. %s\nTabella Z ugello: %s. %s'
                          % (self._testo_tabella(), stato,
                             self._testo_ugello(),
                             'in uso' if self.tabella_z_ugello else
                             'non in uso (tabella_z_ugello: False)'))

    # ------------------------------------------------------------------
    # Correzione Z fissa per testina, fuori stampa. E' lo stesso valore
    # che OpenCreator aggiorna col baby-step (zoffset.json): qui si scrive
    # a mano, con la numerazione 1-4, senza prendere la testina.
    # ------------------------------------------------------------------
    LIMITE_Z_TESTINA = 0.3

    def cmd_z_testina(self, gcmd):
        tc = self.printer.lookup_object('creator5_toolchanger', None)
        if tc is None or not hasattr(tc, '_write_z_adjustment'):
            raise gcmd.error('rc_turbo: correzione Z di OpenCreator non '
                             'trovata in questa versione')
        tc._load_zoffset_json()
        testina = gcmd.get_int('TESTINA', 0, minval=0, maxval=4)
        z = gcmd.get_float('Z', None)
        aggiungi = gcmd.get_float('AGGIUNGI', None)
        if testina and (z is not None or aggiungi is not None):
            if z is not None and aggiungi is not None:
                raise gcmd.error('Usa Z= oppure AGGIUNGI=, non tutti e due')
            stats = self.printer.lookup_object('print_stats', None)
            stato = stats.get_status(self.reactor.monotonic())['state'] \
                if stats else ''
            if stato in ('printing', 'paused') or getattr(tc, 'busy', False):
                raise gcmd.error('Durante la stampa usa il baby-step: '
                                 'OpenCreator lo salva da solo')
            t = testina - 1
            vecchio = tc.z_adjustments[t]
            nuovo = z if z is not None else vecchio + aggiungi
            if abs(nuovo) > self.LIMITE_Z_TESTINA:
                raise gcmd.error('Correzione %.3f mm oltre +/-%.2f mm: '
                                 'meglio rifare C5_CALIBRATE_OFFSETS'
                                 % (nuovo, self.LIMITE_Z_TESTINA))
            tc._write_z_adjustment(gcmd, t, nuovo)
            gcmd.respond_info('Testina %d: correzione Z %+.3f -> %+.3f mm '
                              '(negativo = ugello piu\' vicino al piatto). '
                              'Vale dalla prossima presa della testina.'
                              % (testina, vecchio, nuovo))
        righe = ['Testina %d: %+.3f mm' % (t + 1, tc.z_adjustments[t])
                 for t in range(4) if not testina or t == testina - 1]
        gcmd.respond_info('Correzione Z per testina (baby-step salvato):\n'
                          + '\n'.join(righe))

    # ------------------------------------------------------------------
    # Taratura Z dell'ugello sul piattello di calibrazione
    # freddo -> 300 -> 260 -> 220 -> freddo, 3 tocchi per temperatura.
    # Il tocco e' quello di OpenCreator (_probe_fixture_z, sensore della
    # levelboard), con lo stesso limite di discesa che calcolano loro.
    # ------------------------------------------------------------------
    def _tocchi(self, gcmd, tc, tool, etichetta):
        x = tc.station_x + tc.tool_fixture_shift_x
        y = tc.station_y
        valori = []
        for _ in range(int(self.valori['tara_ugello_tocchi'])):
            valori.append(tc._with_motion(
                gcmd, lambda: tc._probe_fixture_z(gcmd, x, y)))
        scarto = max(valori) - min(valori)
        media = sum(valori) / len(valori)
        gcmd.respond_info('testina %d %s: %s -> media %.4f (scarto %.4f)' % (
            tool + 1, etichetta, ' '.join('%.4f' % v for v in valori), media,
            scarto))
        if scarto > self.valori['tara_ugello_scarto_tocchi']:
            raise gcmd.error('testina %d %s: tocchi diversi di %.3f mm (max %.3f): '
                             'punta sporca? Taratura annullata'
                             % (tool + 1, etichetta, scarto,
                                self.valori['tara_ugello_scarto_tocchi']))
        return media

    def _aspetta_freddo(self, gcmd, heater, soglia):
        ora = self._ora()
        fine = ora + 1800.
        prossimo = ora
        while True:
            temp = heater.get_temp(ora)[0]
            if temp <= soglia:
                return
            if self.printer.is_shutdown():
                raise gcmd.error('Stampante in errore')
            if ora >= fine:
                raise gcmd.error('Ugello non sceso a %.0f C in 30 minuti'
                                 % soglia)
            if ora >= prossimo:
                gcmd.respond_info('Raffreddamento ugello: %.0f C (obiettivo '
                                  '%.0f C)' % (temp, soglia))
                prossimo = ora + 60.
            ora = self.reactor.pause(ora + 1.)

    def cmd_tara_ugello(self, gcmd):
        if self._stato_stampa() in ('printing', 'paused'):
            raise gcmd.error('Non durante una stampa')
        if not gcmd.get_int('BUILDPLATE_REMOVED', 0, minval=0, maxval=1):
            raise gcmd.error('Togli il piatto (come per la calibrazione '
                             'offset) e aggiungi BUILDPLATE_REMOVED=1')
        testine = self._testine_da_tarare(gcmd)
        temps = gcmd.get('TEMPS', None)
        temps = ([float(x) for x in temps.split(',') if x.strip()]
                 if temps else list(self.temp_tara_ugello))
        if not temps or min(temps) < 170. or max(temps) > 300.:
            raise gcmd.error('TEMPS tra 170 e 300 C')
        tc = self._toolchanger(gcmd)
        ora = self._ora()
        th = self.printer.lookup_object('toolhead').get_status(ora)
        if th.get('homed_axes', '') != 'xyz':
            raise gcmd.error('Fai l\'homing (C5_HOME_FOR_PRINT) prima di '
                             'togliere il piatto')
        letto = self.pheaters.heaters.get('heater_bed')
        if letto is not None and (letto.target_temp > 0.
                                  or letto.get_temp(ora)[0] > 35.):
            raise gcmd.error('Piatto spento e sotto i 35 C: il piattello '
                             'non deve risentire del piatto')
        guidata = gcmd.get_int('GUIDATA', 0, minval=0, maxval=1)
        try:
            self._tara_ugello_testine(gcmd, tc, testine, temps)
        except Exception as e:
            if guidata:
                self._fine_guidata('NON riuscita: %s' % str(e)[:150])
            raise
        if guidata:
            self._fine_guidata('Riuscita: tabella salvata (RC_TABELLA_Z per '
                               'vederla).')

    def _fine_guidata(self, esito):
        esito = esito.replace('"', "'").replace('|', '/')
        try:
            self.gcode.run_script_from_command(
                '_RC_TU_PASSO PASSO=fine ESITO="%s"' % esito)
        except Exception:
            logging.exception('rc_turbo: finestra fine taratura')

    def _tara_ugello_testine(self, gcmd, tc, testine, temps):
        esiti = {}
        for tool in testine:
            try:
                self._tara_ugello_testina(gcmd, tc, tool, temps)
                esiti[tool] = 'ok'
            except Exception as e:
                if self.printer.is_shutdown() or len(testine) == 1:
                    raise
                esiti[tool] = str(e)
                gcmd.respond_info('testina %d non tarata: %s' % (tool + 1, e))
        if len(testine) > 1:
            riepilogo = ', '.join('testina %d %s' % (t + 1, 'ok' if v == 'ok'
                                               else 'NON tarata')
                                  for t, v in sorted(esiti.items()))
            if any(v != 'ok' for v in esiti.values()):
                raise gcmd.error('Taratura ugelli: ' + riepilogo)
            gcmd.respond_info('Taratura ugelli: ' + riepilogo)

    def _testine_da_tarare(self, gcmd):
        """TOOL=n, TOOLS=0,2 oppure TOOLS=ALL (TUTTE)."""
        testo = gcmd.get('TOOLS', None)
        if testo is None:
            testo = gcmd.get('TOOL', None)
        if testo is None:
            raise gcmd.error('Indica TOOL=n, TOOLS=0,2 o TOOLS=ALL')
        testo = str(testo).strip().upper()
        if testo in ('ALL', 'TUTTE'):
            return [0, 1, 2, 3]
        testine = []
        for parte in testo.replace('T', '').split(','):
            parte = parte.strip()
            if parte not in ('0', '1', '2', '3'):
                raise gcmd.error('Testine valide: 0..3 o ALL')
            if int(parte) not in testine:
                testine.append(int(parte))
        return testine

    def _tara_ugello_testina(self, gcmd, tc, tool, temps):
        ora = self._ora()
        heater = self.pheaters.heaters[heater_of(tool)]
        t_freddo = heater.get_temp(ora)[0]
        if t_freddo > 40.:
            raise gcmd.error('testina %d e\' a %.0f C: aspetta che sia fredda'
                             % (tool + 1, t_freddo))
        if hasattr(tc, '_load_extruder_json'):
            tc._load_extruder_json()
        riferimento = tc.measurements[tool][2]
        run = self.gcode.run_script_from_command
        _, _, montata = tc._preflight(gcmd)
        tc._dock_for_offset_reference(gcmd, montata)
        # Controllo piatto tolto + limite di discesa, come OpenCreator
        pin_z = tc._with_motion(gcmd, lambda: tc._check_plate_removed(gcmd))
        tc._stock_pin_approach_z = pin_z - 5.
        punti = {}
        try:
            run('AFC_SELECT_TOOL TOOL=%s' % heater_of(tool))
            if tc._preflight(gcmd)[2] != tool:
                raise gcmd.error('testina %d non montata' % (tool + 1))
            freddo1 = self._tocchi(gcmd, tc, tool, 'freddo %.0f C'
                                   % t_freddo)
            fabbrica = freddo1 - riferimento
            gcmd.respond_info('testina %d freddo rispetto a extruder.json: %+.4f mm'
                              '%s' % (tool + 1, fabbrica, '' if abs(fabbrica)
                                      <= 0.02 else ' (oltre 0,02: la '
                                      'fabbrica forse misura a caldo, o '
                                      'punta sporca)'))
            # Senza filamento (consigliato) niente spurgo: resta la passata
            # sul silicone, che toglie i residui sciolti dal caldo.
            try:
                con_filamento = self._filamento(tool)
            except Exception:
                con_filamento = False
            gcmd.respond_info('testina %d %s filamento: %s' % (
                tool + 1, 'con' if con_filamento else 'senza',
                'spurgo + pulizia prima di ogni tocco' if con_filamento
                else 'solo pulizia prima di ogni tocco'))
            # Dal piu' caldo al piu' freddo: una sola salita, poi gradini in
            # discesa, e il raffreddamento finale parte dalla temperatura bassa.
            for temp in sorted(temps, reverse=True):
                run('_RC_TARA_UGELLO_SCALDA T=%d TEMP=%.0f SOAK=%.0f '
                    'SPURGO=%d' % (tool, temp,
                                   self.valori['tara_ugello_soak_s'],
                                   1 if con_filamento else 0))
                punti[temp] = self._tocchi(gcmd, tc, tool, '%.0f C' % temp)
            run('_RC_TARA_UGELLO_RAFFREDDA T=%d' % tool)
            self._aspetta_freddo(gcmd, heater, t_freddo
                                 + self.valori['tara_ugello_margine_freddo'])
            run('SET_FAN_SPEED FAN=fanM106 SPEED=0')
            t_finale = heater.get_temp(self._ora())[0]
            freddo2 = self._tocchi(gcmd, tc, tool, 'freddo finale %.0f C'
                                   % t_finale)
        finally:
            tc._stock_pin_approach_z = None
            try:
                run('SET_FAN_SPEED FAN=fanM106 SPEED=0')
                run('_RC_TARA_Z_FINE')
            except Exception:
                logging.exception('rc_turbo: fine taratura ugello')
        deriva = freddo2 - freddo1
        if abs(deriva) > self.valori['tara_ugello_scarto_freddo']:
            raise gcmd.error('Freddo iniziale e finale diversi di %.3f mm: '
                             'qualcosa si e\' mosso, taratura scartata'
                             % deriva)
        freddo = (freddo1 + freddo2) / 2.
        tabella = {round((t_freddo + t_finale) / 2., 1):
                   freddo - riferimento}
        for temp, z in punti.items():
            tabella[temp] = z - riferimento
        fuori = [t for t, v in tabella.items() if abs(v) > LIMITE_TABELLA]
        if fuori:
            raise gcmd.error('Valori oltre %.2f mm a %s C: non salvati'
                             % (LIMITE_TABELLA, fuori))
        self.tabella_ugello[tool] = {
            'riferimento': riferimento, 'punti': tabella,
            'data': time.strftime('%Y-%m-%d %H:%M'),
            'ore': round(self.ore.get(tool, 0.), 1)}
        self.avvisi_ugello.discard(tool)
        self._salva_tabella_z()
        coeff = 0.00045
        try:
            dati, _ = tc._read_stock_json(tc.test_json_path)
            coeff = float(dati['tempOffset'])
        except Exception:
            pass
        righe = ['%.0f C: allungamento %+.3f mm (formula %+.3f)'
                 % (t, punti[t] - freddo, (t - 120.) * coeff)
                 for t in sorted(punti)]
        gcmd.respond_info('Tabella ugello testina %d salvata:\n%s'
                          % (tool + 1, '\n'.join(righe)))

    # ------------------------------------------------------------------
    # Stato
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Finestra "Abbina colori" (Fluidd e schermo): filamenti del file ->
    # testine reali con la mappa di AFC, poi stampa
    # ------------------------------------------------------------------
    def _cartella_gcode(self):
        sd = self.printer.lookup_object('virtual_sdcard', None)
        return getattr(sd, 'sdcard_dirname', None)

    def _file_recenti(self, quanti=8):
        base = self._cartella_gcode()
        if not base or not os.path.isdir(base):
            return []
        trovati = []
        for radice, cartelle, files in os.walk(base):
            cartelle[:] = [c for c in cartelle if not c.startswith('.')]
            for nome in files:
                if nome.startswith('.') or not nome.lower().endswith(
                        ('.gcode', '.gco', '.g')):
                    continue
                pieno = os.path.join(radice, nome)
                try:
                    trovati.append((os.path.getmtime(pieno),
                                    os.path.relpath(pieno, base)))
                except OSError:
                    pass
        trovati.sort(reverse=True)
        return [r for _, r in trovati[:quanti]]

    def _abbina_carica(self, rel, recenti):
        testo = ''
        try:
            with open(os.path.join(self._cartella_gcode(), rel), 'rb') as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - CODA_FILE))
                testo = f.read().decode('utf-8', 'replace')
        except (OSError, TypeError):
            pass
        fil = filamenti_da_testo(testo)
        n = min(4, max(len(fil['colori']), len(fil['tipi']), len(fil['pesi']), 1))
        if fil['pesi']:
            usati = [i for i in range(n) if i < len(fil['pesi']) and fil['pesi'][i] > 0]
        else:
            usati = list(range(n))
        teste = self._teste_mappate()
        self.abbina = dict(fil, file=rel, recenti=recenti, usati=usati or [0],
                           mappa={i: teste[i] for i in (usati or [0])})
        return self.abbina

    def _prompt(self, righe):
        for r in righe:
            self.gcode.respond_raw('// action:' + r.replace('\n', ' '))

    def _abbina_doppie(self, st):
        viste, doppie = set(), set()
        for i in st['usati']:
            t = st['mappa'][i]
            (doppie if t in viste else viste).add(t)
        return doppie

    def _abbina_per_colore(self, st, corsie):
        coppie = []
        for i in st['usati']:
            for t, c in corsie.items():
                d = distanza_colori(st['colori'][i] if i < len(st['colori']) else '',
                                    c['colore'])
                if d is None:
                    continue
                tipo = st['tipi'][i] if i < len(st['tipi']) else ''
                if tipo and c['materiale'] and tipo != c['materiale']:
                    d += 300.  # a parita' di colore vince lo stesso materiale
                coppie.append((d, i, t))
        fatti, libere = set(), set(range(4))
        for _, i, t in sorted(coppie):
            if i in fatti or t not in libere:
                continue
            st['mappa'][i] = t
            fatti.add(i)
            libere.discard(t)
        for i in st['usati']:
            if i not in fatti and libere:
                st['mappa'][i] = min(libere)
                libere.discard(st['mappa'][i])

    def _abbina_mostra(self, st, avviso=''):
        corsie = self._corsie()
        pulito = lambda t: str(t).replace('|', '/')
        def testa(t):
            c = corsie.get(t, {})
            return ' '.join(x for x in ('%d' % (t + 1), nome_colore(c.get('colore')),
                                        c.get('materiale', '')) if x)
        in_stampa = self._stato_stampa() in ('printing', 'paused')
        r = ['prompt_end', 'prompt_begin Abbina colori',
             'prompt_text File: %s%s' % (pulito(os.path.basename(st['file'])),
                                         ' (%s)' % st['tempo'] if st['tempo'] else ''),
             'prompt_button_group_start',
             'prompt_button Cambia file|RC_ABBINA ELENCO=1|secondary']
        if any(rgb_da_hex(c['colore']) for c in corsie.values()):
            r.append('prompt_button Per colore|RC_ABBINA AUTO=1|secondary')
        r += ['prompt_button 1-1|RC_ABBINA UNO=1|secondary',
              'prompt_button_group_end']
        # Legenda delle testine una volta sola: nei pulsanti (stretti, la
        # finestra di Fluidd e' larga ~450 px) restano numero e pallino
        r.append(pulito('prompt_text Testine:  %s  \u00b7  %s' % (testa(0), testa(1))))
        r.append(pulito('prompt_text %s  \u00b7  %s' % (testa(2), testa(3))))
        for i in st['usati']:
            colore = st['colori'][i] if i < len(st['colori']) else ''
            tipo = st['tipi'][i] if i < len(st['tipi']) else ''
            peso = st['pesi'][i] if i < len(st['pesi']) else 0.
            dati = ' - '.join(x for x in (nome_colore(colore) or colore, tipo,
                                          ('%.1f g' % peso).replace('.', ',') if peso else '')
                              if x)
            r.append(pulito('prompt_text Filamento %d: %s  ->  testina %d'
                            % (i + 1, dati, st['mappa'][i] + 1)))
            r.append('prompt_button_group_start')
            for t in range(4):
                etichetta = ('%d %s' % (t + 1, pallino_colore(
                    corsie.get(t, {}).get('colore')))).strip()
                r.append(pulito('prompt_button %s' % etichetta)
                         + '|RC_ABBINA F=%d T=%d|%s' % (
                             i, t, 'primary' if st['mappa'][i] == t else 'secondary'))
            r.append('prompt_button_group_end')
            mat = corsie.get(st['mappa'][i], {}).get('materiale', '')
            if tipo and mat and tipo != mat:
                r.append(pulito('prompt_text ATTENZIONE: il file vuole %s, sulla '
                                'testina %d c\'e\' %s.' % (tipo, st['mappa'][i] + 1, mat)))
        doppie = self._abbina_doppie(st)
        if doppie:
            r.append('prompt_text Due filamenti sulla stessa testina: correggi '
                     'prima di stampare.')
        if in_stampa:
            r.append('prompt_text Stampa in corso: l\'abbinamento si fa a '
                     'stampante ferma.')
        if avviso:
            r.append(pulito('prompt_text ' + avviso))
        r.append('prompt_footer_button Annulla|RC_ABBINA AZIONE=ANNULLA|error')
        if not doppie and not in_stampa:
            r.append('prompt_footer_button Solo abbina|RC_ABBINA AZIONE=ABBINA|secondary')
            r.append('prompt_footer_button Stampa|RC_ABBINA AZIONE=STAMPA|primary')
        r.append('prompt_show')
        self._prompt(r)

    def _abbina_elenco(self, st):
        r = ['prompt_end', 'prompt_begin Scegli il file']
        for k, rel in enumerate(st['recenti']):
            nome = os.path.basename(rel).replace('|', '/')
            if len(nome) > 48:
                nome = nome[:45] + '...'
            r.append('prompt_button %s|RC_ABBINA FILE_N=%d|%s' % (
                nome, k, 'primary' if rel == st['file'] else 'secondary'))
        r += ['prompt_footer_button Indietro|RC_ABBINA MOSTRA=1|secondary',
              'prompt_show']
        self._prompt(r)

    def _abbina_applica(self, gcmd, st, stampa):
        if self._stato_stampa() in ('printing', 'paused'):
            return self._abbina_mostra(st)
        if self._abbina_doppie(st):
            return self._abbina_mostra(st)
        if stampa and re.search(r'[;"*#\n]', st['file']):
            return self._abbina_mostra(st, 'Il nome del file contiene ; " * o #: '
                                       'rinominalo per stamparlo da qui.')
        corsie = self._corsie()
        righe = ['RESET_AFC_MAPPING RUNOUT=no']
        for i in st['usati']:
            t = st['mappa'][i]
            if t not in corsie:
                return self._abbina_mostra(
                    st, 'Non trovo la corsia AFC della testina %d.' % (t + 1))
            if t != i:
                righe.append('SET_MAP LANE=%s MAP=T%d' % (corsie[t]['nome'], i))
        for riga in righe:
            self.gcode.run_script_from_command(riga)
        teste = self._teste_mappate()
        sbagliate = [i for i in st['usati'] if teste[i] != st['mappa'][i]]
        if sbagliate:
            return self._abbina_mostra(st, 'La stampante non ha preso '
                                       'l\'abbinamento: riprova.')
        self._prompt(['prompt_end'])
        gcmd.respond_info('Abbina colori: %s' % ', '.join(
            'filamento %d -> testina %d' % (i + 1, st['mappa'][i] + 1)
            for i in st['usati']))
        if stampa:
            self.gcode.run_script_from_command(
                'SDCARD_PRINT_FILE FILENAME="%s"' % st['file'])

    def cmd_abbina(self, gcmd):
        p = self._parametri(gcmd)
        st = getattr(self, 'abbina', None)
        azione = p.get('AZIONE', '').upper()
        if azione == 'ANNULLA':
            self._prompt(['prompt_end'])
            return
        if st is None or not p:
            recenti = self._file_recenti()
            if not recenti:
                self._prompt(['prompt_end', 'prompt_begin Abbina colori',
                              'prompt_text Nessun file G-code sulla stampante.',
                              'prompt_footer_button Chiudi|RC_ABBINA AZIONE=ANNULLA|error',
                              'prompt_show'])
                return
            st = self._abbina_carica(recenti[0], recenti)
        if 'ELENCO' in p:
            return self._abbina_elenco(st)
        if 'FILE_N' in p:
            k = gcmd.get_int('FILE_N', 0, minval=0)
            if k < len(st['recenti']):
                st = self._abbina_carica(st['recenti'][k], st['recenti'])
        if 'F' in p and 'T' in p:
            f = gcmd.get_int('F', 0, minval=0, maxval=3)
            t = gcmd.get_int('T', 0, minval=0, maxval=3)
            if f in st['mappa']:
                st['mappa'][f] = t
        if 'AUTO' in p:
            self._abbina_per_colore(st, self._corsie())
        if 'UNO' in p:
            for i in st['usati']:
                st['mappa'][i] = i
        if azione in ('STAMPA', 'ABBINA'):
            return self._abbina_applica(gcmd, st, azione == 'STAMPA')
        self._abbina_mostra(st)

    def cmd_stato(self, gcmd):
        cf = self.printer.lookup_object('configfile')
        s = cf.get_status(self._ora()).get('settings', {})
        massimi = ', '.join('%s %s' % (n, s.get(n, {}).get('max_temp', '?'))
                            for n in ('extruder', 'heater_bed',
                                      'heater_generic ' + self.camera_nome))
        righe = [
            'limite ugelli: %s (max %d)' % (self.limite_ugelli,
                                            self.max_ugelli),
            'guardia camera: %s' % self.guardia_camera,
            'spurgo prima presa: %s, torre: %s' % (
                self.spurgo_prima_presa, 'attiva' if self._torre()
                else 'spenta'),
            'carico: %s' % self.carico,
            'tabella Z piatto: %s (%s)' % (self.tabella_z_piatto,
                                          self._testo_tabella()),
            'tabella Z ugello: %s (%s)' % (self.tabella_z_ugello,
                                          self._testo_ugello()),
            'mesh di riserva: %s ("%s")' % (self.riserva_mesh,
                                            self.mesh_riserva),
            'ripresa dopo il cambio: %s (%s; fatte in questa stampa: %d)' % (
                self.ripresa_cambio, ', '.join('%s %+g mm' % kv for kv in
                                               sorted(self.ripresa_extra.items())),
                self.riprese_fatte),
            'ripresa in movimento sulla torre: %s (%g mm per mm di riga; '
            'non finite: %d)' % (self.ripresa_in_movimento,
                                 self.ripresa_per_mm, self.riprese_perse),
            'ritrazione in movimento sulla torre: %s (%g mm per mm; fatte: %d)'
            % (self.ritrazione_in_movimento, self.ritrazione_per_mm,
               self.ritrazioni_mobili),
            'mosse di cambio riportate sul piatto (Orca, piu\' piatti): %d'
            % self.mosse_riportate,
            'tempi: %s' % self.tempi,
            'temperature massime: ' + massimi,
            'ugelli in coda: %s' % (', '.join(self.in_coda) or 'nessuno'),
        ]
        gcmd.respond_info('Creator Turbo\n' + '\n'.join(righe))

    def get_status(self, eventtime=None):
        stato = dict(self.valori)
        stato.update({
            'mesh_profilo_riserva': self.mesh_riserva,
            'temperature_materiali': dict(self.materiali),
            'spurgo_prima_presa': self.spurgo_prima_presa,
            'carico': self.carico,
            'torre': self._torre(),
            'pronte': sorted(self.pronte),
            'in_partenza': self.in_partenza,
            'taratura_attiva': self.taratura is not None,
            'tabella_z': {('%g' % k): v for k, v in self.tabella_z.items()},
            'tabella_ugello_testine': sorted(self.tabella_ugello),
            'in_coda': list(self.in_coda),
            'materiali_file': list(self.materiali_file),
            'riprese_fatte': self.riprese_fatte,
            'riprese_perse': self.riprese_perse,
            'temp_testine': {str(k): v for k, v in self.temp_testine.items()},
        })
        return stato


def load_config(config):
    return RCTurbo(config)

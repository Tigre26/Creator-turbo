# Prove a secco di Creator Turbo (senza stampante).
#   python3 tests/test_rc_turbo.py            logica del modulo
#   KALICO=/percorso/kalico python3 tests/test_rc_turbo.py   anche le macro
import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("rc_turbo",
                                              ROOT / "klippy" / "rc_turbo.py")
rc = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(rc)


class FakeReactor:
    NOW = 0.

    def __init__(self):
        self.t = 1000.
        self.timers = []

    def monotonic(self):
        return self.t

    def pause(self, until):
        self.t = max(self.t, until)
        for cb in list(self.timers):
            cb(self.t)
        return self.t

    def register_timer(self, cb, when):
        self.timers.append(cb)


class FakeHeater:
    def __init__(self, name, temp=25., max_power=1.):
        self.name, self.temp, self.target_temp = name, temp, 0.
        self.min_temp, self.max_temp = 0., 320.
        self.last_pwm_value, self.max_power = 0., max_power

    def get_name(self):
        return self.name

    def get_temp(self, eventtime):
        return self.temp, self.target_temp

    def set_temp(self, t):
        self.target_temp = t

    def get_max_power(self):
        return self.max_power


class FakeConfig:
    def __init__(self, printer, values=None):
        self.printer, self.values = printer, values or {}

    def get_printer(self):
        return self.printer

    def _get(self, key, default):
        return self.values.get(key, default)

    get = _get

    def getboolean(self, key, default):
        return self._get(key, default)

    def getint(self, key, default, **kw):
        return int(self._get(key, default))

    def getfloat(self, key, default, **kw):
        v = self._get(key, default)
        return None if v is None else float(v)

    def error(self, msg):
        return Exception(msg)


def make(values=None, cartella=None):
    reactor = FakeReactor()
    gcode = mock.Mock()
    gcode.register_command.return_value = None
    heaters = mock.Mock()
    heaters.heaters = {n: FakeHeater(n) for n in rc.EXTRUDERS}
    heaters.heaters['chamber_heater'] = FakeHeater('heater_generic chamber_heater',
                                                   max_power=.8)
    applied = []

    # firma di Kalico dal 03/12/2026: anche gcmd
    def orig_set(heater, temp, wait=False, gcmd=None):
        applied.append((heater.name, temp, wait))
        heaters.ultimo_gcmd = gcmd
        heater.set_temp(temp)
    heaters.set_temperature = orig_set
    configfile = mock.Mock()
    configfile.get_status.return_value = {'settings': {
        'verify_heater chamber_heater': {'hysteresis': 5.}}}
    objects = {'gcode': gcode, 'heaters': heaters, 'configfile': configfile,
               'toolhead': mock.Mock()}
    printer = mock.Mock()
    printer.get_reactor.return_value = reactor
    printer.is_shutdown.return_value = False
    printer.lookup_object.side_effect = lambda n, d=None: objects.get(n, d)
    printer.get_start_args.return_value = {
        'config_file': os.path.join(cartella or tempfile.mkdtemp(),
                                    'printer.cfg')}
    turbo = rc.load_config(FakeConfig(printer, values))
    turbo._pronto()
    return turbo, reactor, heaters.heaters, applied, gcode


class RipresaInMovimento(unittest.TestCase):
    def setUp(self):
        self.turbo = make({'ripresa_cambio': True,
                           'ripresa_extra': 'PETG:0.5, PLA:-0.8'})[0]
        self.turbo._torre = lambda: True
        self.gm = mock.Mock()
        self.gm.absolute_extrude = False
        self.gm.absolute_coord = True
        self.pos = [100., 100., 40., 0.]
        self.gm.get_status.side_effect = (
            lambda t: {'gcode_position': list(self.pos)})
        self.turbo.printer.lookup_object.side_effect = (
            lambda n, d=None: self.gm if n == 'gcode_move' else d)
        self.turbo.materiali_file = ['PLA'] * 4
        self.turbo.ripresa = -0.8
        self.turbo.ripresa_armata = True

    def g1(self, **params):
        gcmd = mock.Mock()
        p = {k: str(v) for k, v in params.items()}
        gcmd.get_command_parameters.return_value = p
        visti = []
        self.turbo._attorno_g1(lambda g: visti.append(dict(p)), gcmd)
        if 'X' in p: self.pos[0] = float(p['X'])
        if 'Y' in p: self.pos[1] = float(p['Y'])
        return visti[0]

    def test_niente_da_ferma_e_poi_sulle_righe(self):
        # G1 E3 F1800 da ferma: resta solo la velocita'
        self.assertEqual(self.g1(E=3, F=1800), {'F': '1800'})
        self.assertAlmostEqual(self.turbo.ripresa_mobile, 2.2)
        self.assertEqual(self.g1(Y=99.5), {'Y': '99.5'})   # spostamento: niente
        # riga di 10 mm: +2 mm (0,2 per mm)
        self.assertAlmostEqual(float(self.g1(X=110, E=0.5)['E']), 2.5)
        # riga di 10 mm: il resto, 0,2
        self.assertAlmostEqual(float(self.g1(X=100, E=0.5)['E']), 0.7)
        self.assertEqual(self.turbo.ripresa_mobile, 0.)
        self.assertEqual(float(self.g1(X=110, E=0.5)['E']), 0.5)
        self.assertEqual(self.turbo.riprese_fatte, 1)
        self.assertEqual(self.turbo.riprese_perse, 0)

    def test_ritrazione_prima_di_finire(self):
        self.g1(E=3, F=1800)
        self.g1(X=105, E=0.2)                 # +1 mm
        self.assertEqual(float(self.g1(E=-0.8)['E']), -0.8)
        self.assertEqual(self.turbo.ripresa_mobile, 0.)
        self.assertEqual(self.turbo.riprese_perse, 1)

    def test_senza_torre_da_ferma_come_prima(self):
        self.turbo._torre = lambda: False
        self.assertAlmostEqual(float(self.g1(E=3)['E']), 2.2)
        self.assertEqual(self.turbo.ripresa_mobile, 0.)

    def test_spenta(self):
        self.turbo.ripresa_in_movimento = False
        self.assertAlmostEqual(float(self.g1(E=3)['E']), 2.2)


class MappaTestine(unittest.TestCase):
    def prova(self, mappe):
        turbo = make()[0]
        afc = mock.Mock()
        afc.get_status.return_value = {'lanes': ['extruder%d' % i
                                                 for i in range(4)]}
        corsie = {}
        for i in range(4):
            c = mock.Mock()
            c.get_status.return_value = {'extruder': 'extruder%d' % i,
                                         'map': mappe[i]}
            corsie['AFC_lane extruder%d' % i] = c
        turbo.printer.lookup_object.side_effect = (
            lambda n, d=None: afc if n == 'AFC' else corsie.get(n, d))
        return turbo

    def test_senza_mappa_uguale(self):
        t = self.prova(['T0', 'T1', 'T2', 'T3'])
        self.assertEqual(t._materiali_per_testina(['PLA', 'PETG']),
                         ['PLA', 'PETG'])

    def test_scambio(self):
        # T0 del file stampato dalla testina 3, T2 dalla testina 1
        t = self.prova(['T2', 'T1', 'T0', 'T3'])
        self.assertEqual(t._teste_mappate(), [2, 1, 0, 3])
        self.assertEqual(
            t._materiali_per_testina(['PETG', 'PLA', 'ASA', 'TPU']),
            ['ASA', 'PLA', 'PETG', 'TPU'])

    def test_senza_afc(self):
        t = make()[0]
        t.printer.lookup_object.side_effect = lambda n, d=None: d
        self.assertEqual(t._teste_mappate(), [0, 1, 2, 3])


class MossePiatto(unittest.TestCase):
    """Difetto di Orca con piu' piatti: mosse di cambio spostate del piatto."""
    def setUp(self):
        self.turbo = make()[0]
        self.turbo.area_file = (0., 0., 256., 256.)
        self.stato = 'printing'
        self.gm = mock.Mock()
        self.gm.absolute_coord = True
        self.gm.absolute_extrude = False
        self.scarto = [0., 0.]
        self.gm.get_status.side_effect = lambda t: {
            'position': [190. + self.scarto[0], 238. + self.scarto[1], 1., 0.],
            'gcode_position': [190., 238., 1., 0.]}
        self.th = mock.Mock()
        self.th.get_status.return_value = {
            'axis_minimum': [-2., -5., -10., 0.], 'axis_maximum': [310., 260., 270., 0.]}
        stats = mock.Mock()
        stats.get_status.side_effect = lambda t: {'state': self.stato}
        oggetti = {'gcode_move': self.gm, 'toolhead': self.th, 'print_stats': stats}
        self.turbo.printer.lookup_object.side_effect = (
            lambda n, d=None: oggetti.get(n, d))

    def g1(self, **params):
        gcmd = mock.Mock()
        p = {k: str(v) for k, v in params.items()}
        gcmd.get_command_parameters.return_value = p
        visti = []
        self.turbo._attorno_g1(lambda g: visti.append(dict(p)), gcmd)
        return visti[0]

    def test_funzioni(self):
        testo = '; printable_area = 0x0,256x0,256x256,0x256\n'
        self.assertEqual(rc.area_da_testo(testo), (0., 0., 256., 256.))
        self.assertIsNone(rc.area_da_testo('niente'))
        self.assertAlmostEqual(rc.riporta_coordinata(496.95, 0., 256.), 189.75)
        self.assertAlmostEqual(rc.riporta_coordinata(-68.2697, 0., 256.), 238.9303)
        self.assertAlmostEqual(rc.riporta_coordinata(120., 0., 256.), 120.)
        self.assertIsNone(rc.riporta_coordinata(290., 0., 256.))

    def test_piatto_4(self):
        p = self.g1(X=496.95, Y=-68.2697, F=18000)
        self.assertEqual(p, {'X': '189.750', 'Y': '238.930', 'F': '18000'})
        self.assertEqual(self.turbo.mosse_riportate, 1)

    def test_piatto_2_solo_x(self):
        self.assertEqual(self.g1(X=496.95, Y=238.93, F=18000)['X'], '189.750')

    def test_con_scarto_testina(self):
        # l'offset della testina conta per i limiti, non per la correzione
        self.scarto[:] = [2., -1.]
        self.assertEqual(self.g1(X=496.95, Y=-68.2697)['Y'], '238.930')

    def test_dentro_la_macchina_non_si_tocca(self):
        for x in (264., 298., 309.):   # silicone, dock, quasi fine corsa
            self.assertEqual(self.g1(X=x, Y=2)['X'], str(x))
        self.assertEqual(self.turbo.mosse_riportate, 0)

    def test_non_e_il_difetto(self):
        self.assertEqual(self.g1(X=580, Y=100)['X'], '580')   # 580-307,2 = 272,8
        self.assertEqual(self.turbo.mosse_riportate, 0)

    def test_condizioni(self):
        self.assertEqual(self.g1(X=496.95, Y=10, E=1)['X'], '496.95')  # estrude
        self.gm.absolute_coord = False
        self.assertEqual(self.g1(X=496.95, Y=10)['X'], '496.95')       # relative
        self.gm.absolute_coord = True
        self.stato = 'standby'
        self.assertEqual(self.g1(X=496.95, Y=10)['X'], '496.95')       # fuori stampa
        self.stato = 'printing'
        self.turbo.in_cambio = True
        self.assertEqual(self.g1(X=496.95, Y=10)['X'], '496.95')       # dentro il cambio
        self.turbo.in_cambio = False
        self.turbo.area_file = None
        self.assertEqual(self.g1(X=496.95, Y=10)['X'], '496.95')       # file senza area
        self.assertEqual(self.turbo.mosse_riportate, 0)


class FakeGcmd:
    def __init__(self, **params):
        self.params = {k: str(v) for k, v in params.items()}
        self.info = []

    def get_command_parameters(self):
        return dict(self.params)

    def get_int(self, nome, default=None, minval=None, maxval=None):
        v = int(self.params.get(nome, default))
        if minval is not None:
            v = max(minval, v)
        if maxval is not None:
            v = min(maxval, v)
        return v

    def respond_info(self, msg):
        self.info.append(msg)


def gcode_finto(colori, tipi, pesi):
    return ('G1 X1\n' * 50 + '; filament used [g] = %s\n' % ', '.join(pesi)
            + '; CONFIG_BLOCK_START\n; filament_colour = %s\n' % ';'.join(colori)
            + '; filament_type = %s\n; CONFIG_BLOCK_END\n' % ';'.join(tipi)
            + '; estimated printing time (normal mode) = 3h 3m 56s\n')


class AbbinaColori(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.scrivi('vecchio.gcode', ['#FFFFFF'], ['PLA'], ['5.0'], 100)
        self.scrivi('BABBO 3 colori.gcode', ['#000000', '#FFFFFF', '#D80000', '#FFA69A'],
                    ['PLA'] * 4, ['10.15', '16.50', '22.07', '0.00'], 200)
        self.turbo, _, _, _, self.gcode = make()
        self.righe, self.script = [], []
        self.gcode.respond_raw.side_effect = self.righe.append
        self.gcode.run_script_from_command.side_effect = self.esegui
        self.mappa = {'extruder%d' % i: ['T%d' % i] for i in range(4)}
        self.colori = ['#E31B23', '#FFFFFF', '#000000', '#FFA69A']
        self.materiali = ['PLA', 'PLA', 'PLA', 'PETG']
        self.stato = 'standby'
        sd = mock.Mock()
        sd.sdcard_dirname = self.dir
        afc = mock.Mock()
        afc.get_status.return_value = {'lanes': list(self.mappa)}
        stats = mock.Mock()
        stats.get_status.side_effect = lambda t: {'state': self.stato}
        corsie = {}
        for i in range(4):
            c = mock.Mock()
            c.get_status.side_effect = (lambda t, i=i: {
                'extruder': 'extruder%d' % i, 'map': list(self.mappa['extruder%d' % i]),
                'color': self.colori[i], 'material': self.materiali[i]})
            corsie['AFC_lane extruder%d' % i] = c
        oggetti = dict(corsie, virtual_sdcard=sd, AFC=afc, print_stats=stats)
        self.turbo.printer.lookup_object.side_effect = (
            lambda n, d=None: oggetti.get(n, d))

    def scrivi(self, nome, colori, tipi, pesi, mtime):
        percorso = os.path.join(self.dir, nome)
        with open(percorso, 'w') as f:
            f.write(gcode_finto(colori, tipi, pesi))
        os.utime(percorso, (mtime, mtime))

    def esegui(self, riga):
        self.script.append(riga)
        if riga.startswith('RESET_AFC_MAPPING'):
            for i in range(4):
                self.mappa['extruder%d' % i] = ['T%d' % i]
        if riga.startswith('SET_MAP'):
            corsia = riga.split('LANE=')[1].split()[0]
            cmd = riga.split('MAP=')[1].strip()
            altra = [k for k, v in self.mappa.items() if cmd in v][0]
            if altra != corsia:
                self.mappa[altra], self.mappa[corsia] = self.mappa[corsia], [cmd]

    def premi(self, **p):
        del self.righe[:]
        g = FakeGcmd(**p)
        self.turbo.cmd_abbina(g)
        return g

    def testo(self):
        return '\n'.join(self.righe)

    def test_apre_l_ultimo_file_con_i_filamenti_usati(self):
        self.premi()
        t = self.testo()
        self.assertIn('// action:prompt_begin Abbina colori', t)
        self.assertIn('File: BABBO 3 colori.gcode (3h 3m 56s)', t)
        self.assertIn('Filamento 1: \u26ab Nero - PLA - 10,2 g  ->  testina 1', t)
        self.assertIn('Filamento 3:', t)
        self.assertNotIn('Filamento 4:', t)  # 0 g: non usato
        self.assertIn('prompt_button 3 \u26ab|RC_ABBINA F=0 T=2|secondary', t)
        self.assertIn('prompt_button 4|RC_ABBINA F=0 T=3|secondary', t)  # salmone: niente pallino
        self.assertIn('Testine:  1 \U0001f534 Rosso PLA  \u00b7  2 \u26aa Bianco PLA', t)
        self.assertIn('prompt_text 3 \u26ab Nero PLA  \u00b7  4 Salmone PETG', t)
        self.assertIn('prompt_footer_button Stampa|RC_ABBINA AZIONE=STAMPA|primary', t)
        self.assertTrue(self.righe[-1].endswith('prompt_show'))

    def test_per_colore_e_stampa(self):
        self.premi()
        self.premi(AUTO=1)
        self.assertEqual(self.turbo.abbina['mappa'], {0: 2, 1: 1, 2: 0})
        g = self.premi(AZIONE='STAMPA')
        self.assertEqual(self.script, [
            'RESET_AFC_MAPPING RUNOUT=no', 'SET_MAP LANE=extruder2 MAP=T0',
            'SET_MAP LANE=extruder0 MAP=T2',
            'SDCARD_PRINT_FILE FILENAME="BABBO 3 colori.gcode"'])
        self.assertEqual(self.turbo._teste_mappate()[:3], [2, 1, 0])
        self.assertIn('filamento 1 -> testina 3', g.info[0])
        self.assertEqual(self.righe, ['// action:prompt_end'])

    def test_doppione_blocca(self):
        self.premi()
        self.premi(F=1, T=0)
        t = self.testo()
        self.assertIn('stessa testina', t)
        self.assertNotIn('AZIONE=STAMPA', t)
        self.premi(AZIONE='STAMPA')
        self.assertEqual(self.script, [])

    def test_avviso_materiale(self):
        self.premi()
        self.premi(F=2, T=3)
        self.assertIn("il file vuole PLA, sulla testina 4 c'e' PETG", self.testo())

    def test_solo_abbina_non_stampa(self):
        self.premi()
        self.premi(F=0, T=1)
        self.premi(F=1, T=0)
        self.premi(AZIONE='ABBINA')
        self.assertEqual(self.script, ['RESET_AFC_MAPPING RUNOUT=no',
                                       'SET_MAP LANE=extruder1 MAP=T0',
                                       'SET_MAP LANE=extruder0 MAP=T1'])
        # riaprendo la finestra si vede la mappa impostata
        self.premi()
        self.assertEqual(self.turbo.abbina['mappa'], {0: 1, 1: 0, 2: 2})

    def test_in_stampa_niente(self):
        self.stato = 'printing'
        self.premi()
        self.assertNotIn('AZIONE=STAMPA', self.testo())
        self.premi(AZIONE='STAMPA')
        self.assertEqual(self.script, [])

    def test_elenco_e_cambio_file(self):
        self.premi()
        self.premi(ELENCO=1)
        t = self.testo()
        self.assertIn('prompt_button BABBO 3 colori.gcode|RC_ABBINA FILE_N=0|primary', t)
        self.assertIn('prompt_button vecchio.gcode|RC_ABBINA FILE_N=1|secondary', t)
        self.premi(FILE_N=1)
        self.assertEqual(self.turbo.abbina['file'], 'vecchio.gcode')
        self.assertIn('Filamento 1: \u26aa Bianco - PLA - 5,0 g', self.testo())

    def test_nome_file_pericoloso(self):
        self.scrivi('a;b.gcode', ['#000000'], ['PLA'], ['1.0'], 300)
        self.premi()
        self.premi(AZIONE='STAMPA')
        self.assertNotIn('SDCARD_PRINT_FILE', ' '.join(self.script))
        self.assertIn('rinominalo', self.testo())

    def test_nomi_colori(self):
        self.assertEqual(rc.nome_colore('#D80000'), '\U0001f534 Rosso')
        self.assertEqual(rc.nome_colore('FFFFFFFF'), '\u26aa Bianco')
        self.assertEqual(rc.nome_colore(''), '')
        self.assertEqual(rc.nome_colore('#FFA69A'), 'Salmone')


class RitrazioneInMovimento(unittest.TestCase):
    def setUp(self):
        self.turbo, r, h, applied, self.gcode = make({'ripresa_cambio': True})
        t = self.turbo
        t._torre = lambda: True
        t._stato_stampa = lambda: 'printing'
        self.th = mock.Mock()
        self.gm = mock.Mock()
        self.gm.absolute_extrude = False
        self.gm.absolute_coord = True
        self.pos = [126.5, 178.9, 40., 0.]
        self.gm.get_status.side_effect = (
            lambda tt: {'gcode_position': list(self.pos)})
        t.printer.lookup_object.side_effect = (
            lambda n, d=None: {'gcode_move': self.gm,
                               'toolhead': self.th}.get(n, d))
        self.m400 = []
        self.gcode.run_script_from_command.reset_mock()

    def cmd(self, **params):
        g = mock.Mock()
        p = {k: str(v) for k, v in params.items()}
        g.get_command_parameters.return_value = p
        return g, p

    def g1(self, **params):
        g, p = self.cmd(**params)
        visti = []
        self.turbo._attorno_g1(lambda x: visti.append(dict(p)), g)
        if 'X' in p: self.pos[0] = float(p['X'])
        if 'Y' in p: self.pos[1] = float(p['Y'])
        return visti[0] if visti else None

    def fine_spurgo(self):
        g, p = self.cmd(ADVANCE=0)
        self.turbo._attorno_pa(lambda x: None, g)
        g, p = self.cmd()
        self.turbo._attorno_m400(lambda x: self.m400.append(1), g)

    def test_niente_fermata_e_ritrae_sulla_spirale(self):
        self.fine_spurgo()
        self.assertEqual(self.m400, [])            # M400 non eseguito
        self.assertEqual(self.g1(E=-3, F=1800), {'F': '1800'})
        self.th.wait_moves.assert_not_called()
        self.assertAlmostEqual(self.turbo.ritrazione_mobile, 3.)
        self.g1(F=30000)
        # primo pezzo di spirale 0,5 mm: -0,5
        r = self.g1(X=127.0, Y=178.9, Z=40.02)
        self.assertAlmostEqual(float(r['E']), -0.5)
        for i in range(10):
            self.g1(X=127.0 + (i % 2) * 0.5 - 0.5 * (i % 2 == 0) + 0.5,
                    Y=178.9)
        self.assertEqual(self.turbo.ritrazione_mobile, 0.)
        self.assertEqual(self.turbo.ritrazioni_mobili, 1)

    def test_il_resto_prima_del_cambio(self):
        self.fine_spurgo()
        self.g1(E=-3, F=1800)
        self.g1(X=127.5, Y=178.9)                  # -1
        self.turbo._chiudi_ritrazione()
        sc = self.gcode.run_script_from_command.call_args[0][0]
        self.assertIn('G1 E-2.0000 F1800', sc)
        self.assertEqual(self.turbo.ritrazione_mobile, 0.)

    def test_m400_normale_se_non_segue_la_ritrazione(self):
        self.fine_spurgo()
        self.assertEqual(self.g1(X=130, E=0.5)['E'], '0.5')
        self.th.wait_moves.assert_called_once()    # aspetta come l'M400

    def test_m400_senza_rampa_normale(self):
        g, p = self.cmd()
        self.turbo._attorno_m400(lambda x: self.m400.append(1), g)
        self.assertEqual(self.m400, [1])

    def test_pa_di_un_estrusore_non_conta(self):
        g, p = self.cmd(ADVANCE=0, EXTRUDER='extruder1')
        self.turbo._attorno_pa(lambda x: None, g)
        self.assertFalse(self.turbo.rampa_vista)


class RipresaMenoPLA(unittest.TestCase):
    def prova(self, materiale, e, assoluto=False):
        turbo, reactor, h, applied, gcode = make(
            {'ripresa_extra': 'PETG:0.5, PLA:-0.8'})
        turbo.materiali_file = [materiale] * 4
        turbo.ripresa = turbo._extra_ripresa(1)
        turbo.ripresa_armata = True
        turbo._torre = lambda: False
        gm = mock.Mock()
        gm.absolute_extrude = assoluto
        turbo.printer.lookup_object.side_effect = (
            lambda n, d=None: gm if n == 'gcode_move' else mock.Mock())
        g = mock.Mock()
        p = {'E': e}
        g.get_command_parameters.return_value = p
        turbo._attorno_g1(lambda x: None, g)
        return p['E']

    def test_pla_toglie_0_8(self):
        self.assertEqual(self.prova('PLA', '3'), '2.20000')

    def test_petg_resta_piu(self):
        self.assertEqual(self.prova('PETG', '3'), '3.50000')

    def test_mai_negativa(self):
        self.assertEqual(self.prova('PLA', '0.5'), '0.00000')

    def test_estrusione_assoluta_non_tocca(self):
        self.assertEqual(self.prova('PLA', '3', assoluto=True), '3')


class AlzaPrimaDelCambio(unittest.TestCase):
    def prova(self, z, tool=2, stato='printing'):
        turbo, reactor, h, applied, gcode = make({'tempi': False})
        turbo._stato_stampa = lambda: stato
        turbo.spurgo_prima_presa = False
        turbo.ultima_testina = 0
        th = mock.Mock()
        th.get_position.return_value = [100., 100., z, 0.]
        th.get_status.return_value = {'axis_maximum': [300., 300., 300., 0.]}
        turbo.printer.lookup_object.side_effect = (
            lambda n, d=None: th if n == 'toolhead' else mock.Mock())
        ordine = []
        gcode.run_script_from_command.side_effect = (
            lambda sc: ordine.append(sc))
        m = mock.Mock()
        m.get_int.side_effect = lambda k, d=None, **kw: tool
        turbo._attorno_cambio(lambda x: ordine.append('CAMBIO'), m)
        return ordine

    def test_sale_prima_di_andare_al_dock(self):
        o = self.prova(62.)
        self.assertEqual(o[-1], 'CAMBIO')
        self.assertIn('G1 X8.00 Z2.00 F6000', o[0])   # in diagonale
        self.assertIn('RESTORE_GCODE_STATE NAME=rc_alza_cambio MOVE=0', o[0])

    def test_non_sfora_il_massimo(self):
        self.assertIn('G1 X8.00 Z1.00 F6000', self.prova(298.)[0])
        self.assertEqual(self.prova(299.5), ['CAMBIO'])

    def test_fino_alla_corsia_dei_dock(self):
        turbo, reactor, h, applied, gcode = make({'tempi': False})
        th = mock.Mock()
        th.get_position.return_value = [130., 180., 62., 0.]
        th.get_status.return_value = {'axis_maximum': [300., 300., 300., 0.]}
        tc = mock.Mock()
        tc.approach_x = 250.
        turbo.printer.lookup_object.side_effect = (
            lambda n, d=None: {'toolhead': th,
                               'creator5_toolchanger': tc}.get(n, mock.Mock()))
        turbo._alza_prima_del_cambio()
        sc = gcode.run_script_from_command.call_args[0][0]
        self.assertIn('G1 X120.00 Z2.00 F18000', sc)
        th.get_position.return_value = [255., 180., 62., 0.]   # gia' oltre
        turbo._alza_prima_del_cambio()
        sc = gcode.run_script_from_command.call_args[0][0]
        self.assertIn('G1 X8.00 Z2.00 F6000', sc)

    def test_vicino_al_bordo_in_verticale(self):
        turbo, reactor, h, applied, gcode = make({'tempi': False})
        th = mock.Mock()
        th.get_position.return_value = [298.5, 100., 62., 0.]
        th.get_status.return_value = {'axis_maximum': [300., 300., 300., 0.]}
        turbo.printer.lookup_object.side_effect = (
            lambda n, d=None: th if n == 'toolhead' else mock.Mock())
        turbo._alza_prima_del_cambio()
        sc = gcode.run_script_from_command.call_args[0][0]
        self.assertIn('G1 Z2.00 F600', sc)

    def test_scalda_al_dock(self):
        turbo, reactor, h, applied, gcode = make({'tempi': False})
        e1 = h['extruder1']
        e1.get_temp = lambda t: (180., 220.)
        turbo._scalda_al_dock(1)
        sc = gcode.run_script_from_command.call_args[0][0]
        self.assertEqual(sc, 'TEMPERATURE_WAIT SENSOR=extruder1 MINIMUM=217.0')
        gcode.run_script_from_command.reset_mock()
        e1.get_temp = lambda t: (219., 220.)        # gia' calda
        turbo._scalda_al_dock(1)
        gcode.run_script_from_command.assert_not_called()
        e1.get_temp = lambda t: (140., 0.)          # in coda, niente target
        turbo._scalda_al_dock(1)
        gcode.run_script_from_command.assert_not_called()

    def test_niente_se_stessa_testina_o_fuori_stampa(self):
        self.assertEqual(self.prova(62., tool=0), ['CAMBIO'])
        self.assertEqual(self.prova(62., stato='standby'), ['CAMBIO'])


class FirmaKalico(unittest.TestCase):
    def test_gcmd_passato_al_piatto_e_agli_ugelli(self):
        # M140 su Kalico nuovo: set_temperature(heater, temp, wait, gcmd).
        # La 0.5.17 non lo accettava: "Internal error on command M140".
        turbo, reactor, h, applied, gcode = make()
        piatto = FakeHeater('heater_bed')
        gcmd = object()
        turbo.pheaters.set_temperature(piatto, 60., False, gcmd)
        self.assertEqual(applied[-1], ('heater_bed', 60., False))
        self.assertIs(turbo.pheaters.ultimo_gcmd, gcmd)
        turbo.pheaters.set_temperature(h['extruder'], 200., False, gcmd)
        self.assertEqual(applied[-1], ('extruder', 200., False))
        self.assertIs(turbo.pheaters.ultimo_gcmd, gcmd)
        # e la firma vecchia continua ad andare
        turbo.pheaters.set_temperature(piatto, 0.)
        self.assertEqual(applied[-1], ('heater_bed', 0., False))


class Funzioni(unittest.TestCase):
    def test_interpola(self):
        p = {25.: 0., 60.: -0.02, 110.: -0.06}
        self.assertEqual(rc.interpola(p, 10), 0.)
        self.assertAlmostEqual(rc.interpola(p, 85), -0.04)
        self.assertEqual(rc.interpola(p, 120), -0.06)
        self.assertIsNone(rc.interpola({}, 50))

    def test_torre(self):
        self.assertTrue(rc.torre_da_testo("; enable_prime_tower = 1\n"))
        self.assertFalse(rc.torre_da_testo("; enable_prime_tower = 0\n"))
        self.assertIsNone(rc.torre_da_testo("; altro = 1\n"))
        # l'interruttore da solo: la stampa per oggetto non lo spegne piu'
        self.assertTrue(rc.torre_da_testo(
            "; enable_prime_tower = 1\n; print_sequence = by object\n"))

    def test_torre_nel_file(self):
        import tempfile
        d = tempfile.mkdtemp()
        def file(contenuto):
            p = os.path.join(d, 'f%d.gcode' % len(os.listdir(d)))
            with open(p, 'wb') as f:
                f.write(contenuto)
            return p
        corpo = b'G1 X1 Y1\n' * 50000
        # Orca 2.5 per oggetto: torre vera nel corpo del file
        self.assertTrue(rc.file_ha_torre(file(corpo + b'; CP TOOLCHANGE START\n' + corpo)))
        self.assertTrue(rc.file_ha_torre(file(corpo + b';TYPE:Prime tower\n')))
        # interruttore acceso ma nessuna torre generata
        self.assertFalse(rc.file_ha_torre(file(corpo + b'; enable_prime_tower = 1\n')))
        # segno a cavallo tra due blocchi di lettura
        segno = b'; WIPE_TOWER_START'
        self.assertTrue(rc.file_ha_torre(
            file(b'x' * (100 - 5) + segno + b'\n'), blocco=100))
        self.assertIsNone(rc.file_ha_torre(os.path.join(d, 'non_esiste.gcode')))

    def test_materiali(self):
        t = rc.leggi_materiali("DEFAULT:220, pla:220,\n ASA:250")
        self.assertEqual(t, {'DEFAULT': 220., 'PLA': 220., 'ASA': 250.})


class LimiteUgelli(unittest.TestCase):
    def test_terzo_in_coda_poi_parte(self):
        turbo, reactor, h, applied, _ = make()
        turbo.pheaters.set_temperature(h['extruder'], 220.)
        turbo.pheaters.set_temperature(h['extruder1'], 220.)
        turbo.pheaters.set_temperature(h['extruder2'], 220.)
        self.assertEqual(h['extruder2'].target_temp, 0.)
        self.assertIn('extruder2', turbo.in_coda)
        h['extruder'].temp = 216.          # entro 5 C: non conta piu'
        reactor.pause(reactor.t + 1)
        self.assertEqual(h['extruder2'].target_temp, 220.)
        self.assertFalse(turbo.in_coda)

    def test_abbassare_e_spegnere_subito(self):
        turbo, reactor, h, applied, _ = make()
        for n in ('extruder', 'extruder1'):
            turbo.pheaters.set_temperature(h[n], 250.)
        h['extruder2'].temp = 200.
        turbo.pheaters.set_temperature(h['extruder2'], 150.)   # raffredda
        self.assertEqual(h['extruder2'].target_temp, 150.)
        turbo.pheaters.set_temperature(h['extruder3'], 220.)
        self.assertIn('extruder3', turbo.in_coda)
        turbo.pheaters.set_temperature(h['extruder3'], 0.)
        self.assertNotIn('extruder3', turbo.in_coda)

    def test_attesa_m109_in_coda(self):
        turbo, reactor, h, applied, _ = make()
        for n in ('extruder', 'extruder1'):
            turbo.pheaters.set_temperature(h[n], 250.)

        def scalda(t):
            h['extruder'].temp = 250.
        reactor.timers.insert(0, scalda)
        turbo.pheaters.set_temperature(h['extruder2'], 240., True)
        self.assertEqual(applied[-1], ('extruder2', 240., True))


class GuardiaCamera(unittest.TestCase):
    def test_abbassa_su_calo_lento(self):
        turbo, reactor, h, _, gcode = make()
        cam = h['chamber_heater']
        cam.set_temp(65.)
        cam.temp = 64.
        reactor.pause(reactor.t + 2)      # raggiunto
        cam.last_pwm_value = .8           # al massimo
        for i in range(240):
            cam.temp = 64. - i * 0.03     # ~1,8 C/min
            reactor.pause(reactor.t + 1)
        self.assertLess(cam.target_temp, 65.)
        self.assertGreaterEqual(cam.target_temp, 55.)
        self.assertLessEqual(cam.temp, cam.target_temp)
        self.assertGreaterEqual(cam.temp, cam.target_temp - 5)

    def test_non_tocca_su_calo_rapido(self):
        turbo, reactor, h, _, _ = make()
        cam = h['chamber_heater']
        cam.set_temp(65.)
        cam.temp = 64.
        reactor.pause(reactor.t + 2)
        cam.last_pwm_value = .8
        for i in range(90):
            cam.temp = 64. - i * 0.2      # 12 C/min: sonda sospetta
            reactor.pause(reactor.t + 1)
        self.assertEqual(cam.target_temp, 65.)

    def test_non_tocca_in_salita(self):
        turbo, reactor, h, _, _ = make()
        cam = h['chamber_heater']
        cam.set_temp(65.)
        cam.last_pwm_value = .8
        for i in range(120):
            cam.temp = 30. + i * 0.1
            reactor.pause(reactor.t + 1)
        self.assertEqual(cam.target_temp, 65.)


class TabellaZ(unittest.TestCase):
    def test_sostituisce_solo_il_piatto(self):
        def orig(hotend, coeff, bed, fl):
            return ((hotend - 120.) * coeff - (0.08 if bed >= 100. else 0.)
                    - (0.06 if fl < 0.11 else 0.))
        cartella = tempfile.mkdtemp()
        with open(os.path.join(cartella, rc.TABELLA_Z), 'w') as f:
            json.dump({'piatto': {'25': 0., '110': -0.05}}, f)
        turbo, *_ = make({'tabella_z_piatto': True}, cartella)
        c = turbo._correzione_z(orig, 250., 0.00045, 110., 0.2)
        self.assertAlmostEqual(c, 130 * 0.00045 - 0.05)
        turbo.tabella_z_piatto = False
        c = turbo._correzione_z(orig, 250., 0.00045, 110., 0.2)
        self.assertAlmostEqual(c, 130 * 0.00045 - 0.08)
        turbo.taratura = {'tool': 0}
        c = turbo._correzione_z(orig, 250., 0.00045, 110., 0.2)
        self.assertAlmostEqual(c, 130 * 0.00045)

    def test_piatto_caldo_regolabile(self):
        def orig(hotend, coeff, bed, fl):
            return ((hotend - 120.) * coeff - (0.08 if bed >= 100. else 0.)
                    - (0.06 if fl < 0.11 else 0.))
        turbo, *_ = make({'piatto_caldo_mm': -0.04})
        self.assertAlmostEqual(turbo._correzione_z(orig, 265., 0.00045, 110.,
                                                   0.2), 145 * 0.00045 - 0.04)
        self.assertAlmostEqual(turbo._correzione_z(orig, 220., 0.00045, 60.,
                                                   0.2), 100 * 0.00045)


class TabellaUgello(unittest.TestCase):
    def orig(self, hotend, coeff, bed, fl):
        return ((hotend - 120.) * coeff - (0.08 if bed >= 100. else 0.)
                - (0.06 if fl < 0.11 else 0.))

    def prepara(self, riferimento=1.406):
        turbo, reactor, h, applied, gcode = make({'tabella_z_ugello': True})
        tc = mock.Mock()
        tc.measurements = [[0., 0., 1.4], [0., 0., 1.5], [0., 0., riferimento],
                           [0., 0., 1.4]]
        turbo.printer.lookup_object.side_effect = (
            lambda n, d=None: tc if n == 'creator5_toolchanger' else
            {'gcode': gcode, 'heaters': turbo.pheaters,
             'toolhead': mock.Mock()}.get(n, d))
        turbo.tabella_ugello = {2: {'riferimento': 1.406,
                                    'punti': {25.: 0., 220.: 0.03,
                                              260.: 0.05}, 'data': ''}}
        return turbo, tc

    def test_sostituisce_la_stima(self):
        turbo, tc = self.prepara()
        turbo.testina_z = 2
        c = turbo._correzione_z(self.orig, 240., 0.00045, 60., 0.2)
        self.assertAlmostEqual(c, 0.04)          # interpolata, niente formula
        turbo.testina_z = 1                      # T1 senza tabella
        c = turbo._correzione_z(self.orig, 240., 0.00045, 60., 0.2)
        self.assertAlmostEqual(c, 120 * 0.00045)

    def test_tabella_vecchia_ignorata(self):
        turbo, tc = self.prepara(riferimento=1.420)
        turbo.testina_z = 2
        c = turbo._correzione_z(self.orig, 240., 0.00045, 60., 0.2)
        self.assertAlmostEqual(c, 120 * 0.00045)

    def test_piano_una_testina_alla_volta(self):
        turbo, tc = self.prepara()
        visti = []

        def vecchio(gcmd):
            p = gcmd.params
            tc.print_z_corrections = [None] * 4
            for t in range(4):
                if 'HOTEND%d' % t in p:
                    visti.append((t, turbo.testina_z))
                    tc.print_z_corrections[t] = turbo._correzione_z(
                        self.orig, float(p['HOTEND%d' % t]), 0.00045,
                        60., 0.2)
        turbo.gcode.create_gcode_command.side_effect = (
            lambda c, l, p: mock.Mock(params=p))
        gcmd = mock.Mock()
        gcmd.get_command_parameters.return_value = {
            'HOTEND0': '220', 'HOTEND2': '260', 'BED': '60'}
        turbo._attorno_piano_z(vecchio, gcmd)
        self.assertEqual(visti, [(0, 0), (2, 2)])
        self.assertAlmostEqual(tc.print_z_corrections[2], 0.05)
        self.assertAlmostEqual(tc.print_z_corrections[0], 100 * 0.00045)
        self.assertIsNone(tc.print_z_corrections[1])


class CorrezioneZTestina(unittest.TestCase):
    def prepara(self, stato='standby'):
        turbo, reactor, h, applied, gcode = make()
        tc = mock.Mock(busy=False)
        tc.z_adjustments = [0., 0., 0., 0.01]
        scritti = []

        def scrivi(gcmd, t, v, backup=True):
            scritti.append((t, v))
            tc.z_adjustments[t] = v
        tc._write_z_adjustment.side_effect = scrivi
        stats = mock.Mock()
        stats.get_status.return_value = {'state': stato}
        turbo.printer.lookup_object.side_effect = (
            lambda n, d=None: {'creator5_toolchanger': tc,
                               'print_stats': stats}.get(n, d))
        return turbo, tc, scritti

    def gcmd(self, **p):
        g = mock.Mock()
        g.get_int.side_effect = lambda k, d=None, **kw: int(p.get(k, d))
        g.get_float.side_effect = (
            lambda k, d=None, **kw: None if p.get(k, d) is None
            else float(p.get(k, d)))
        g.error.side_effect = Exception
        return g

    def test_aggiungi_testina_4(self):
        turbo, tc, scritti = self.prepara()
        turbo.cmd_z_testina(self.gcmd(TESTINA=4, AGGIUNGI=-0.02))
        self.assertEqual(scritti[0][0], 3)          # testina 4 = T3
        self.assertAlmostEqual(scritti[0][1], -0.01)

    def test_valore_fisso_e_limite(self):
        turbo, tc, scritti = self.prepara()
        turbo.cmd_z_testina(self.gcmd(TESTINA=1, Z=-0.02))
        self.assertAlmostEqual(tc.z_adjustments[0], -0.02)
        with self.assertRaises(Exception):
            turbo.cmd_z_testina(self.gcmd(TESTINA=1, Z=-0.5))

    def test_rifiuta_in_stampa(self):
        turbo, tc, scritti = self.prepara('printing')
        with self.assertRaises(Exception):
            turbo.cmd_z_testina(self.gcmd(TESTINA=4, AGGIUNGI=-0.02))
        self.assertEqual(scritti, [])

    def test_solo_elenco(self):
        turbo, tc, scritti = self.prepara('printing')
        turbo.cmd_z_testina(self.gcmd())
        self.assertEqual(scritti, [])


class CambioTestina(unittest.TestCase):
    def test_stessa_testina_non_conta(self):
        turbo, reactor, h, applied, gcode = make({'tempi': True})
        turbo._stato_stampa = lambda: 'printing'
        turbo._temp_stampa = lambda t: 220.
        turbo.torre_file, turbo.torre_forzata = False, None
        turbo.ultima_testina, turbo.pronte, turbo.cambi = 2, {2}, []
        gcode.run_script_from_command.reset_mock()

        def g(t):
            m = mock.Mock()
            m.get_int.side_effect = lambda k, d=None, **kw: t
            return m
        turbo._attorno_cambio(lambda x: None, g(2))     # gia' montata
        self.assertEqual(turbo.cambi, [])
        gcode.run_script_from_command.assert_not_called()
        turbo._attorno_cambio(lambda x: None, g(3))     # cambio vero
        self.assertEqual(len(turbo.cambi), 1)
        self.assertIn('LENGTH=25', gcode.run_script_from_command.call_args[0][0])
        turbo._attorno_cambio(lambda x: None, g(3))     # di nuovo la stessa
        self.assertEqual(len(turbo.cambi), 1)

    def prova_senza_torre(self, z, pronta=True):
        turbo, reactor, h, applied, gcode = make({'tempi': False})
        turbo._stato_stampa = lambda: 'printing'
        turbo._temp_stampa = lambda t: 215.
        turbo.torre_file, turbo.torre_forzata = False, None
        turbo.ultima_testina = 0
        turbo.pronte = {0, 2} if pronta else {0}
        gm = mock.Mock()
        gm.get_status.return_value = {'gcode_position': [0., 0., z, 0.]}
        turbo.printer.lookup_object.side_effect = (
            lambda n, d=None: gm if n == 'gcode_move' else mock.Mock())
        gcode.run_script_from_command.reset_mock()
        m = mock.Mock()
        m.get_int.side_effect = lambda k, d=None, **kw: 2
        turbo._attorno_cambio(lambda x: None, m)
        return [c[0][0] for c in gcode.run_script_from_command.call_args_list]

    def test_senza_torre_silicone_solo_se_basso(self):
        # Z bassa: scivolo + silicone
        self.assertEqual(self.prova_senza_torre(5.),
                         ['_RC_SPURGO_CAMBIO T=2 LENGTH=12.0 TEMP=215.0 PULISCI=1'])
        self.assertEqual(self.prova_senza_torre(20.),
                         ['_RC_SPURGO_CAMBIO T=2 LENGTH=12.0 TEMP=215.0 PULISCI=1'])
        # pezzo alto: solo scivolo, il piatto non risale al silicone
        self.assertEqual(self.prova_senza_torre(60.),
                         ['_RC_SPURGO_CAMBIO T=2 LENGTH=12.0 TEMP=215.0 PULISCI=0'])
        # prima presa in alto: 25 mm, sempre senza silicone
        self.assertEqual(self.prova_senza_torre(60., pronta=False),
                         ['_RC_SPURGO_CAMBIO T=2 LENGTH=25.0 TEMP=215.0 PULISCI=0'])

    def test_senza_torre_rimette_i_5_mm_alla_ripresa(self):
        turbo, reactor, h, applied, gcode = make({'tempi': False})
        turbo._stato_stampa = lambda: 'printing'
        turbo._temp_stampa = lambda t: 215.
        turbo.torre_file, turbo.torre_forzata = False, None
        turbo.ultima_testina, turbo.pronte = 0, {0, 2}
        turbo.materiali_file = ['PLA', 'PLA', 'PETG', 'PLA']
        m = mock.Mock()
        m.get_int.side_effect = lambda k, d=None, **kw: 2
        turbo._attorno_cambio(lambda x: None, m)
        # 5 mm ritratti da C5_TOOL_PURGE + 0,5 del PETG
        self.assertAlmostEqual(turbo.ripresa, 5.5)

    def prova_torre(self, z, attiva=True):
        turbo, reactor, h, applied, gcode = make(
            {'tempi': False, 'pulizia_cambio': attiva})
        turbo._stato_stampa = lambda: 'printing'
        turbo.torre_file, turbo.torre_forzata = True, None
        turbo.ultima_testina, turbo.pronte = 0, {0}
        gm = mock.Mock()
        gm.get_status.return_value = {'gcode_position': [0., 0., z, 0.]}
        turbo.printer.lookup_object.side_effect = (
            lambda n, d=None: gm if n == 'gcode_move' else mock.Mock())
        gcode.run_script_from_command.reset_mock()
        m = mock.Mock()
        m.get_int.side_effect = lambda k, d=None, **kw: 2
        turbo._attorno_cambio(lambda x: None, m)
        return [c[0][0] for c in gcode.run_script_from_command.call_args_list]

    def test_pulizia_con_torre(self):
        self.assertEqual(self.prova_torre(10.), ['_RC_PULIZIA_CAMBIO'])

    def test_pulizia_spenta_o_troppo_alto(self):
        self.assertEqual(self.prova_torre(10., attiva=False), [])
        self.assertEqual(self.prova_torre(150.), [])


class AttesaDock(unittest.TestCase):
    def prova(self, nome, temp, montata='extruder', stato='printing',
              partenza=False, usate=(0, 1, 2, 3), temp_testine=None):
        turbo, reactor, h, applied, gcode = make({
            'attesa_materiali': True,
            'temperature_materiali': 'DEFAULT:220, PLA:220, PETG:240, ASA:250'})
        turbo._stato_stampa = lambda: stato
        turbo.in_partenza = partenza
        turbo.temp_testine = (temp_testine if temp_testine is not None
                              else {0: 270., 1: 255., 2: 215., 3: 210.})
        turbo.usate_stampa = set(usate)
        turbo.materiali_file = ['ASA', 'PETG', 'PLA', 'PLA']
        th = mock.Mock()
        th.get_extruder.return_value.get_name.return_value = montata
        turbo.printer.lookup_object.side_effect = (
            lambda n, d=None: th if n == 'toolhead' else d)
        heater = mock.Mock()
        heater.get_name.return_value = nome
        return turbo._temp_attesa(heater, temp)

    def test_petg_e_asa_piu_freddi_nel_dock(self):
        self.assertEqual(self.prova('extruder1', 175.), 160.)
        self.assertEqual(self.prova('extruder', 190., montata='extruder3'),
                         170.)

    def test_attesa_mandata_ancora_montata(self):
        # Orca: 'M104 S175 T1 ;cooldown' prima del cambio, T1 ancora montata
        self.assertEqual(self.prova('extruder1', 175., montata='extruder1'),
                         160.)

    def test_senza_temperature_dalla_partenza(self):
        # temperature di stampa mancanti: si usa la tabella dei materiali
        self.assertEqual(self.prova('extruder1', 175., temp_testine={}), 160.)
        self.assertEqual(self.prova('extruder1', 240., temp_testine={}), 240.)

    def test_pla_gia_sotto(self):
        self.assertEqual(self.prova('extruder2', 135.), 135.)

    def test_non_tocca(self):
        self.assertEqual(self.prova('extruder1', 255.), 255.)   # preriscaldo
        self.assertEqual(self.prova('extruder', 270.), 270.)    # montata
        self.assertEqual(self.prova('extruder', 190., usate=(0,)), 190.)  # 1 colore
        self.assertEqual(self.prova('extruder1', 175., stato='standby'), 175.)
        self.assertEqual(self.prova('extruder1', 175., partenza=True), 175.)
        self.assertEqual(self.prova('extruder1', 0.), 0.)

    def test_materiali_dal_file(self):
        self.assertEqual(rc.materiali_da_testo(
            '; filament_type = ASA;PETG;PLA;PLA\n'),
            ['ASA', 'PETG', 'PLA', 'PLA'])


class MeshSalvata(unittest.TestCase):
    def test_scelta_per_temperatura(self):
        prof = {'default': 1, 'rc_base_60': 1, 'rc_base_110': 1}
        self.assertEqual(rc.scegli_profilo(prof, 'rc_base', 45), 'rc_base_60')
        self.assertEqual(rc.scegli_profilo(prof, 'rc_base', 100), 'rc_base_110')
        self.assertEqual(rc.scegli_profilo(prof, 'rc_base', 85), 'rc_base_60')
        self.assertEqual(rc.scegli_profilo(prof, 'rc_base', 0), 'rc_base_60')

    def test_vecchio_nome_e_niente(self):
        self.assertEqual(rc.scegli_profilo({'rc_base': 1}, 'rc_base', 60), 'rc_base')
        self.assertEqual(rc.scegli_profilo({'rc_base': 1, 'rc_base_110': 1},
                                           'rc_base', 60), 'rc_base_110')
        self.assertIsNone(rc.scegli_profilo({'default': 1}, 'rc_base', 60))
        self.assertIsNone(rc.scegli_profilo({'rc_base_x': 1}, 'rc_base', 60))


class MeshSalvataLivellamentoSpento(unittest.TestCase):
    def prova(self, profili, attivo='', pulita=True, partenza=True, riserva=True):
        turbo = make({'riserva_mesh': riserva})[0]
        bm = mock.Mock()
        bm.get_status.return_value = {'profile_name': attivo, 'profiles': profili}
        vecchio_lookup = turbo.printer.lookup_object.side_effect
        turbo.printer.lookup_object.side_effect = (
            lambda n, d=None: bm if n == 'bed_mesh' else vecchio_lookup(n, d))
        turbo.in_partenza, turbo.mesh_pulita = partenza, pulita
        turbo.piatto_stampa = 45.
        turbo.gcode.run_script_from_command.reset_mock()
        turbo._attorno_controllo_partenza(lambda g: None, mock.Mock())
        return [c.args[0] for c in turbo.gcode.run_script_from_command.call_args_list]

    def test_carica_quella_salvata(self):
        self.assertEqual(self.prova({'rc_base_60': 1, 'rc_base_110': 1}),
                         ['BED_MESH_PROFILE LOAD=rc_base_60'])

    def test_non_tocca_se_gia_attiva_o_fuori_partenza(self):
        self.assertEqual(self.prova({'rc_base_60': 1}, attivo='adaptive-1'), [])
        self.assertEqual(self.prova({'rc_base_60': 1}, pulita=False), [])
        self.assertEqual(self.prova({'rc_base_60': 1}, partenza=False), [])
        self.assertEqual(self.prova({'rc_base_60': 1}, riserva=False), [])

    def test_nessuna_salvata(self):
        self.assertEqual(self.prova({}), [])


class MeshCompleta(unittest.TestCase):
    def prova(self, valori, params, partenza=True):
        turbo = make(valori)[0]
        turbo.in_partenza = partenza
        turbo._solo_tempo = lambda nome: (lambda f, g: f(g))

        class Cmd:
            def __init__(self, riga, p):
                self.riga, self.p = riga, p
            def get_command_parameters(self):
                return self.p
        turbo.gcode.create_gcode_command.side_effect = (
            lambda c, riga, p: Cmd(riga, p))
        visto = []
        turbo._attorno_mesh(lambda g: visto.append(g),
                            Cmd('BED_MESH_CALIBRATE', dict(params)))
        return visto[0]

    def test_spenta_non_tocca(self):
        g = self.prova({}, {'ADAPTIVE': '1'})
        self.assertEqual(g.p, {'ADAPTIVE': '1'})

    def test_accesa_tutto_il_piatto(self):
        g = self.prova({'mesh_completa': True}, {'ADAPTIVE': '1'})
        self.assertEqual(g.p['PROBE_COUNT'], '5,5')
        self.assertEqual(g.p['ADAPTIVE'], '1')      # non salva il profilo
        self.assertEqual(g.p['ADAPTIVE_MARGIN'], '1000')
        self.assertIn('PROBE_COUNT=5,5', g.riga)    # rawparams per la macro OC
        self.assertIn('ADAPTIVE_MARGIN=1000', g.riga)

    def test_solo_in_partenza_e_solo_adattiva(self):
        g = self.prova({'mesh_completa': True}, {'ADAPTIVE': '1'}, partenza=False)
        self.assertNotIn('PROBE_COUNT', g.p)
        g = self.prova({'mesh_completa': True}, {'PROFILE': 'rc_base'})
        self.assertEqual(g.p, {'PROFILE': 'rc_base'})

    def test_punti(self):
        g = self.prova({'mesh_completa': True, 'mesh_completa_punti': 6},
                       {'ADAPTIVE': '1'})
        self.assertEqual(g.p['PROBE_COUNT'], '6,6')


class RipresaCambio(unittest.TestCase):
    def setUp(self):
        self.turbo = make({'ripresa_cambio': True})[0]
        self.gm = mock.Mock()
        self.gm.absolute_extrude = False
        self.turbo.printer.lookup_object.side_effect = (
            lambda n, d=None: self.gm if n == 'gcode_move' else d)
        self.turbo.materiali_file = ['PLA', 'PETG', 'PLA', 'PLA']

    def arma(self, v):
        self.turbo.ripresa = v
        self.turbo.ripresa_armata = True

    def g1(self, **params):
        gcmd = mock.Mock()
        p = {k: str(v) for k, v in params.items()}
        gcmd.get_command_parameters.return_value = p
        visti = []
        self.turbo._attorno_g1(lambda g: visti.append(dict(p)), gcmd)
        return visti[0]

    def test_petg_ripresa_piu_lunga_una_volta(self):
        self.arma(self.turbo._extra_ripresa(1))
        self.assertEqual(float(self.g1(E=2.2, F=1800)['E']), 2.7)
        self.assertEqual(float(self.g1(E=2.2)['E']), 2.2)   # solo la prima
        self.assertEqual(self.turbo.riprese_fatte, 1)

    def test_pla_niente(self):
        self.arma(self.turbo._extra_ripresa(0))
        self.assertEqual(float(self.g1(E=2.2)['E']), 2.2)

    def test_non_tocca_movimenti_con_xy_o_assoluti(self):
        self.arma(0.5)
        self.assertEqual(float(self.g1(X=10, E=0.3)['E']), 0.3)
        self.assertEqual(self.turbo.ripresa, 0.)            # annullata
        self.arma(0.5)
        self.gm.absolute_extrude = True
        self.assertEqual(float(self.g1(E=2.2)['E']), 2.2)
        self.arma(0.5)
        self.gm.absolute_extrude = False
        self.assertEqual(float(self.g1(E=-2.2)['E']), -2.2) # ritrazione
        self.assertEqual(float(self.g1(E=3)['E']), 3.5)     # poi la ripresa
        self.assertEqual(self.g1(X=5, Y=5), {'X': '5', 'Y': '5'})  # attende E

    def test_limite_config(self):
        with self.assertRaises(Exception):
            make({'ripresa_cambio': True, 'ripresa_extra': 'PETG:3'})


class PartenzaEFine(unittest.TestCase):
    def test_preriscaldo_solo_testine_a_100(self):
        turbo, reactor, h, applied, gcode = make(
            {'tempi': False, 'preriscaldo_partenza': True})
        for n, t in (('extruder', 100.), ('extruder1', 0.),
                     ('extruder2', 100.)):
            x = FakeHeater(n)
            x.target_temp = t
            turbo.pheaters.heaters[n] = x
        turbo.temp_testine = {0: 220., 1: 220., 2: 140., 3: 220.}
        turbo.in_partenza = True
        visti = []
        turbo.pheaters.set_temperature = lambda h_, t, wait=False: \
            visti.append((h_.name, t))
        turbo._attorno_homing(lambda g: None, mock.Mock())
        self.assertEqual(visti, [('extruder', 150.), ('extruder2', 140.)])

    def test_preriscaldo_spento_o_fuori_partenza(self):
        turbo, reactor, h, applied, gcode = make({'tempi': False})
        x = FakeHeater('extruder')
        x.target_temp = 100.
        turbo.pheaters.heaters['extruder'] = x
        turbo.temp_testine = {0: 220.}
        turbo.in_partenza = True
        turbo.pheaters.set_temperature = mock.Mock()
        turbo._attorno_homing(lambda g: None, mock.Mock())
        turbo.pheaters.set_temperature.assert_not_called()

    def prova_piatto(self, z):
        turbo, reactor, h, applied, gcode = make({'piatto_giu_fine': True})
        tc = mock.Mock(lower_bed_z=246.)
        th = mock.Mock()
        th.get_position.return_value = [0., 0., z, 0.]
        turbo.printer.lookup_object.side_effect = (
            lambda n, d=None: {'creator5_toolchanger': tc,
                               'toolhead': th}.get(n, d))
        visto = []
        turbo._attorno_piatto_giu(lambda g: visto.append(tc.lower_bed_z),
                                  mock.Mock())
        return visto[0], tc.lower_bed_z

    def test_piatto_giu_50(self):
        self.assertEqual(self.prova_piatto(10.), (60., 246.))

    def test_piatto_giu_pezzo_alto(self):
        self.assertEqual(self.prova_piatto(220.), (246., 246.))


class AttesaPiatto(unittest.TestCase):
    def prova(self, target, params=None):
        turbo, reactor, h, applied, gcode = make({'tempi': False})
        tc = mock.Mock(bed_soak_minutes=0.5)
        bed = FakeHeater('heater_bed')
        bed.target_temp = target
        turbo.pheaters.heaters['heater_bed'] = bed
        turbo.printer.lookup_object.side_effect = (
            lambda n, d=None: tc if n == 'creator5_toolchanger' else d)
        visto = []
        gcmd = mock.Mock()
        gcmd.get_command_parameters.return_value = params or {}
        turbo._attorno_attesa_piatto(
            lambda g: visto.append(tc.bed_soak_minutes), gcmd)
        return visto[0], tc.bed_soak_minutes

    def test_pla_30s(self):
        self.assertEqual(self.prova(60.), (0.5, 0.5))

    def test_asa_90s_poi_ripristina(self):
        self.assertEqual(self.prova(110.), (1.5, 0.5))

    def test_minutes_esplicito_rispettato(self):
        self.assertEqual(self.prova(110., {'MINUTES': '5'}), (0.5, 0.5))


class ProceduraTaraUgello(unittest.TestCase):
    def esegui(self, deriva=0., rumore=0., vals=None):
        cartella = tempfile.mkdtemp()
        turbo, reactor, h, applied, gcode = make({}, cartella)
        h['heater_bed'] = FakeHeater('heater_bed')
        ugello = h['extruder1']
        tc = mock.Mock()
        tc.station_x, tc.station_y, tc.tool_fixture_shift_x = 28.8, 215.1, -12.5
        tc.measurements = [[0., 0., 1.4], [0., 0., 1.500], [0., 0., 1.4],
                           [0., 0., 1.500]]
        tc._with_motion.side_effect = lambda g, f, **k: f()
        tc._check_plate_removed.return_value = 5.
        stato_sel = {'t': None}
        tc._preflight.side_effect = lambda g: (None, None, stato_sel['t'])
        tc._read_stock_json.return_value = ({'tempOffset': 0.00045}, '')
        stato = {'n': 0, 'freddi': 0}
        ugelli = h

        def tocco(g, x, y):
            ugello = ugelli[rc.heater_of(stato_sel['t'])]
            stato['n'] += 1
            z = 1.500 + (ugello.temp - 25.) * 0.0002
            if ugello.temp < 40. and stato['freddi'] >= 3:
                z += deriva
            if ugello.temp < 40.:
                stato['freddi'] += 1
            return z + (rumore if stato['n'] % 2 else 0.)
        tc._probe_fixture_z.side_effect = tocco
        objects = {'gcode': gcode, 'heaters': turbo.pheaters,
                   'creator5_toolchanger': tc, 'print_stats': None}
        th = mock.Mock()
        th.get_status.return_value = {'homed_axes': 'xyz'}
        objects['toolhead'] = th
        turbo.printer.lookup_object.side_effect = (
            lambda n, d=None: objects.get(n, d))

        def script(cmd):
            ugello = ugelli[rc.heater_of(stato_sel['t'])] \
                if stato_sel['t'] is not None else None
            if cmd.startswith('AFC_SELECT_TOOL'):
                nome = cmd.split('TOOL=')[1].strip()
                stato_sel['t'] = rc.tool_of(nome)
                stato['freddi'] = 0
            elif cmd.startswith('_RC_TARA_Z_FINE'):
                stato_sel['t'] = None
            elif cmd.startswith('_RC_TARA_UGELLO_SCALDA'):
                ugello.temp = float(cmd.split('TEMP=')[1].split()[0])
            elif cmd.startswith('_RC_TARA_UGELLO_RAFFREDDA'):
                ugello.temp = 28.
        gcode.run_script_from_command.side_effect = script
        gcmd = mock.Mock()
        vals = vals or {'TOOL': 1, 'BUILDPLATE_REMOVED': 1}
        gcmd.get_int.side_effect = lambda k, d=None, **kw: vals.get(k, d)
        gcmd.get.side_effect = lambda k, d=None: vals.get(k, d)
        self.risposte = []
        gcmd.respond_info.side_effect = self.risposte.append
        gcmd.error.side_effect = lambda m: Exception(m)
        turbo.cmd_tara_ugello(gcmd)
        return turbo, tc

    def test_tabella_salvata(self):
        turbo, tc = self.esegui()
        punti = turbo.tabella_ugello[1]['punti']
        self.assertAlmostEqual(punti[220.], 195 * 0.0002, places=6)
        self.assertAlmostEqual(punti[300.], 275 * 0.0002, places=6)
        self.assertAlmostEqual(punti[26.5], 1.5 * 0.0002, places=6)
        self.assertIsNone(tc._stock_pin_approach_z)   # limite ripristinato
        self.assertEqual(tc._probe_fixture_z.call_count, 15)

    def test_piu_testine_e_ore(self):
        turbo, tc = self.esegui(vals={'TOOLS': '1,3', 'BUILDPLATE_REMOVED': 1})
        self.assertEqual(sorted(turbo.tabella_ugello), [1, 3])
        self.assertTrue(any('testina 2 ok, testina 4 ok' in r for r in self.risposte))
        turbo.ore = {1: 600.}
        turbo.tabella_ugello[1]['ore'] = 50.
        turbo._info = mock.Mock()
        turbo._promemoria_taratura({1, 3})
        self.assertEqual(turbo._info.call_count, 1)
        self.assertIn('testina 2: 550 ore', turbo._info.call_args[0][0])

    def test_scelta_testine(self):
        turbo, *_ = make()
        g = mock.Mock()
        g.error.side_effect = lambda m: Exception(m)
        for testo, atteso in (('ALL', [0, 1, 2, 3]), ('0,2', [0, 2]),
                              ('T3', [3])):
            g.get.side_effect = lambda k, d=None, t=testo: (
                t if k == 'TOOLS' else d)
            self.assertEqual(turbo._testine_da_tarare(g), atteso)

    def test_scarta_deriva(self):
        with self.assertRaises(Exception) as e:
            self.esegui(deriva=0.02)
        self.assertIn('scartata', str(e.exception))

    def test_scarta_tocchi_diversi(self):
        with self.assertRaises(Exception) as e:
            self.esegui(rumore=0.03)
        self.assertIn('punta sporca', str(e.exception))


class Manifest(unittest.TestCase):
    def test_file(self):
        m = json.loads((ROOT / "opencreator-plugin.json").read_text())
        for rel in m["klippy_extras"] + [m["klipper_config"]]:
            self.assertTrue((ROOT / rel).is_file(), rel)


@unittest.skipUnless(os.environ.get('KALICO'), 'KALICO non impostato')
class Macro(unittest.TestCase):
    """Config letta con il parser di Kalico, macro compilate con il suo Jinja."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, os.path.join(os.environ['KALICO'], 'klippy'))
        import configparser
        import jinja2
        cls.cp = configparser.RawConfigParser(strict=False)
        cls.cp.read(ROOT / 'config' / 'creator-turbo.cfg')
        cls.env = jinja2.Environment('{%', '%}', '{', '}',
                                     extensions=['jinja2.ext.do',
                                                 'jinja2.ext.loopcontrols'])

    def macro(self, nome):
        return self.env.from_string(self.cp.get('gcode_macro ' + nome,
                                                'gcode'))

    def test_tutte_compilano(self):
        for sez in self.cp.sections():
            if sez.startswith('gcode_macro '):
                self.macro(sez.split(' ', 1)[1])

    def printer(self):
        turbo, *_ = make({'temperature_materiali': self.cp.get(
            'rc_turbo', 'temperature_materiali')})
        stato = turbo.get_status()
        stato['carico'] = True
        settings = {
            'creator5_toolchanger': {'prep_approach_x': 250.,
                                     'prep_approach_y': 250.,
                                     'cooldown_x': 266.5, 'cooldown_y': 13.8,
                                     'cooldown_wipe_z': 1.7},
            'bed_mesh': {'mesh_min': [0., 0.], 'mesh_max': [250., 250.]},
            'probe': {'x_offset': -13., 'y_offset': -4.}}
        return {
            'rc_turbo': stato, 'configfile': {'settings': settings},
            'toolhead': {'axis_maximum': {'z': 300.},
                         'position': {'z': 40.}, 'extruder': 'extruder1',
                         'homed_axes': 'xyz'},
            'gcode_move': {'gcode_position': {'z': 40.2}},
            'extruder1': {'target': 240.},
            'fan_generic fanM106': {'speed': 0.4},
            'print_stats': {'state': 'standby'},
            'creator5_toolchanger': {'active_tool': None},
            'heater_bed': {'target': 60.},
            'AFC': {'lanes': ['extruder0', 'extruder1']},
            'AFC_lane extruder1': {'extruder': 'extruder1',
                                   'material': 'PETG'},
            'AFC_lane extruder0': {'extruder': 'extruder0', 'material': ''},
        }

    def render(self, nome, params, printer=None, detti=None):
        def errore(msg):
            raise RuntimeError(msg)
        p = printer or self.printer()

        class P(dict):
            def __contains__(self, k):
                return dict.__contains__(self, k)

        def dillo(m):
            if detti is not None:
                detti.append(m)
            return ''
        return self.macro(nome).render(
            printer=P(p), params=params, rawparams='',
            action_raise_error=errore, action_respond_info=dillo)

    def linea(self, poligoni, params=None):
        p = self.printer()
        p['gcode_macro _KAMP_Settings'] = {
            'purge_amount': 20., 'purge_height': 0.2, 'tip_distance': 1.2,
            'purge_margin': 10., 'flow_rate': 12.}
        p['toolhead']['max_velocity'] = 600.
        p['exclude_object'] = {'objects': [{'polygon': q} for q in poligoni]}
        sez = 'gcode_macro LINE_PURGE'
        var = {k[9:]: float(self.cp.get(sez, k))
               for k in self.cp.options(sez) if k.startswith('variable_')}
        return self.macro('LINE_PURGE').render(
            printer=p, params=params or {}, action_respond_info=lambda m: '',
            **var)

    def test_linea_davanti_a_destra(self):
        out = self.linea([[[100, 100], [130, 100], [130, 130], [100, 130]]])
        self.assertIn('G0 X226.0 Y5.0', out)
        self.assertIn('G1 X246.0 E20.0', out)

    def test_linea_a_sinistra_se_destra_occupata(self):
        out = self.linea([[[200, 2], [250, 2], [250, 40], [200, 40]]])
        self.assertIn('G0 X10.0 Y5.0', out)

    def test_linea_adattiva_se_davanti_pieno(self):
        out = self.linea([[[2, 2], [254, 2], [254, 40], [2, 40]]])
        self.assertNotIn('Y5.0', out)
        self.assertIn('G1 Y', out)        # lungo Y a sinistra del pezzo

    def test_linea_altre_testine_piu_indietro(self):
        out = self.linea([[[100, 100], [130, 100], [130, 130], [100, 130]]],
                         {'MARGIN': '18'})
        self.assertIn('G0 X226.0 Y13.0', out)

    def test_pulizia_cambio_torna_al_punto(self):
        p = self.printer()
        p['toolhead']['max_velocity'] = 600.
        p['gcode_move']['gcode_position'] = {'x': 120., 'y': 200., 'z': 12.4}
        out = self.macro('_RC_PULIZIA_CAMBIO').render(
            printer=p, params={}, action_respond_info=lambda m: '')
        r = [l.strip() for l in out.splitlines() if l.strip().startswith('G1')]
        self.assertEqual(r[0], 'G1 Z13.4 F600')
        self.assertEqual(r[1], 'G1 X250.0 Y13.8 F18000.0')
        self.assertIn('G1 Z1.7 F600', r)
        self.assertEqual(r[-3:], ['G1 X250.0 F3000', 'G1 X120.0 Y200.0 F18000.0',
                                  'G1 Z12.4 F600'])
        self.assertFalse(any(' E' in l for l in r))

    def test_riscaldo_sopra_il_silicone(self):
        p = self.printer()
        p['toolhead']['max_velocity'] = 600.
        p['gcode_move']['gcode_position']['z'] = 1.0
        out = self.macro('SMART_PARK').render(
            printer=p, params={}, action_respond_info=lambda m: '', z=3.)
        righe = [l.strip() for l in out.splitlines() if l.strip()]
        i = righe.index('G90')
        self.assertEqual(righe[i + 1:i + 6],
                         ['G1 Z3.0 F600', 'G1 X250.0 F18000.0',
                          'G1 Y13.8 F6000', 'G1 X266.5 F3000',
                          'G1 Z3.0 F600'])

    def test_preriscaldo_fino_alla_mesh(self):
        turbo, *_ = make({'preriscaldo_partenza': True})
        turbo.temp_testine = {0: 265., 1: 90.}
        turbo.in_partenza, turbo.mesh_fatta = True, False
        self.assertEqual(turbo._temp_preriscaldo('extruder', 100.), 150.)
        self.assertEqual(turbo._temp_preriscaldo('extruder1', 90.), 90.)
        self.assertEqual(turbo._temp_preriscaldo('extruder', 265.), 265.)
        turbo.mesh_fatta = True
        self.assertEqual(turbo._temp_preriscaldo('extruder', 100.), 100.)

    def test_carico_un_solo_spurgo(self):
        pr = self.printer()
        pr['rc_turbo'] = dict(pr['rc_turbo'], carico_veloce_mm=105.,
                              carico_veloce_v=5., carico_lento_mm=0.,
                              carico_lento_v=3.)
        pr['toolhead']['homed_axes'] = 'xyz'
        pr['heater_bed'] = {'target': 0.}
        out = self.render('_RC_CARICA_ESEGUI', {'TOOL': '1', 'TEMP': '240'},
                          printer=pr)
        self.assertEqual(out.count('C5_TOOL_PURGE'), 1)
        self.assertIn('C5_TOOL_PURGE LENGTH=105.0 SPEED=5.0', out)
        pr['rc_turbo']['carico_lento_mm'] = 45.
        out = self.render('_RC_CARICA_ESEGUI', {'TOOL': '1', 'TEMP': '240'},
                          printer=pr)
        self.assertIn('C5_TOOL_PURGE LENGTH=45.0 SPEED=3.0', out)

    def test_spurgo_senza_torre_silicone_a_richiesta(self):
        base = {'T': '1', 'LENGTH': '12', 'TEMP': '215'}
        con = self.render('_RC_SPURGO_CAMBIO', dict(base, PULISCI='1'))
        senza = self.render('_RC_SPURGO_CAMBIO', dict(base, PULISCI='0'))
        vecchio = self.render('_RC_SPURGO_CAMBIO', base)
        self.assertIn('_RC_PULISCI', con)
        self.assertIn('_RC_PULISCI', vecchio)      # default come prima
        self.assertNotIn('_RC_PULISCI', senza)
        self.assertIn('C5_TOOL_PURGE LENGTH=12.0', senza)  # lo spurgo resta
        # mai giu' a purge_z (8) a stampa avviata: spurga all'altezza attuale
        self.assertIn('KEEP_Z=1', senza)
        self.assertIn('KEEP_Z=1', con)

    def test_pulisci_non_scende_in_stampa(self):
        out = self.render('_RC_PULISCI', {})
        self.assertIn('G1 Z40.2 F600', out)        # esce alla quota del pezzo
        self.assertIn('SET_FAN_SPEED FAN=fanM106 SPEED=0.4', out)  # ripristino

    def test_pulisci_usa_il_tergino_di_opencreator(self):
        # C5_NOZZLE_WIPE_TEST: X250 Y250 -> Y2 -> X264 -> Z2.462
        out = self.render('_RC_PULISCI', {'PASSATE': '2'})
        self.assertIn('G1 X250.0 Y250.0 F6000', out)
        self.assertIn('G1 Y2.0 F6000', out)
        self.assertIn('G1 X264.0 F3000', out)
        self.assertIn('G1 Z2.462 F600', out)
        self.assertNotIn('266.5', out)             # non il punto di raffredd.
        self.assertNotIn('13.8', out)
        # si scende solo dopo essere arrivati sul tergino
        self.assertLess(out.index('G1 X264.0 F3000'), out.index('Z2.462'))

    def test_pulisci_z_regolabile_ma_limitata(self):
        self.assertIn('G1 Z2.2 F600', self.render('_RC_PULISCI', {'Z': '2.2'}))
        # sotto 1,0 non si scende, qualunque cosa si chieda
        self.assertIn('G1 Z1.0 F600', self.render('_RC_PULISCI', {'Z': '0.5'}))
        self.assertIn('G1 Z5.0 F600', self.render('_RC_PULISCI', {'Z': '99'}))

    def test_prova_pulizia_dice_la_z_vera(self):
        detti = []
        self.render('RC_PROVA_PULIZIA', {'TESTINA': '1', 'Z': '0'},
                    detti=detti)
        self.assertIn('Pulizia fatta a Z=1.000 (chiesto 0.000',
                      ' '.join(detti))

    def test_pulisci_mai_in_meno_x_e_dx_limitato(self):
        out = self.render('_RC_PULISCI', {'PASSATE': '1', 'DX': '50'})
        quote = [float(r.split('X')[1].split()[0])
                 for r in out.split('\n') if r.startswith('G1 X2')]
        self.assertGreaterEqual(min(quote[2:]), 264.)   # mai sotto il tergino
        self.assertLessEqual(max(quote), 274.)          # DX troncato a 10

    def test_carica_chiede_materiale(self):
        out = self.render('RC_CARICA', {'TOOL': '1'})
        self.assertNotIn('_RC_CARICA_ESEGUI', out)       # prima chiede
        self.assertIn('action:prompt_begin Carica testina 2', out)
        self.assertIn('PETG (270 C)|RC_CARICA TOOL=1 MATERIAL=PETG SCELTO=1'
                      '|primary', out)                   # quello di prima
        self.assertIn('ASA (280 C)|RC_CARICA TOOL=1 MATERIAL=ASA SCELTO=1'
                      '|secondary', out)
        self.assertIn('action:prompt_show', out)

    def test_carica_dopo_la_scelta(self):
        out = self.render('RC_CARICA', {'TOOL': '1', 'MATERIAL': 'ASA',
                                        'SCELTO': '1'})
        self.assertIn('SET_MATERIAL LANE=extruder1 MATERIAL=ASA', out)
        self.assertIn('_RC_CARICA_ESEGUI TOOL=1 TEMP=280.0', out)  # 250+30
        out = self.render('RC_CARICA', {'TOOL': '0', 'MATERIAL': 'PLA'})
        self.assertNotIn('SET_MATERIAL', out)
        self.assertIn('TEMP=250.0', out)                          # 220+30
        out = self.render('RC_CARICA', {'TOOL': '0', 'TEMP': '290'})
        self.assertIn('TEMP=300.0', out)                          # limite
        self.assertNotIn('prompt_begin', out)

    def test_quadrato(self):
        out = self.render('_RC_QUADRATO', {'X': '110', 'Y': '110',
                                           'RECUPERO': '5'})
        righe = [r.strip() for r in out.splitlines() if r.strip()]
        self.assertIn('G1 Z0.2 F600', righe)
        lunghe = [r for r in righe if r.startswith('G1 X') and ' Y' in r
                  and ' E' in r]
        self.assertEqual(len(lunghe), 60)
        e = float(lunghe[0].split(' E')[1].split()[0])
        self.assertAlmostEqual(e, 30 * 0.5 * 0.2 / (3.14159265 * 0.875 ** 2),
                               places=4)


if __name__ == "__main__":
    unittest.main(verbosity=2)

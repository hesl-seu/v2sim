from v2sim.gui.common import *
from v2sim.gui.langhelper import *

import os, sys, time, traceback, subprocess, ast
from pathlib import Path
from fpowerkit import Grid as PowerGrid, Estimator, Calculator
from feasytools import RangeList, PDUniform
from v2sim import FileDetectResult, V2SimConfig, CHARGING_MODES, DetectFiles, ReadXML, RoadNet
from v2sim.plugins import PluginBase
from v2sim.gen import TrafficGenerator, StationQuery, TripsGenMode, DEFAULT_CNAME
from .utils import *
from .loadingbox import LoadingBox
from .plugin import PluginEditor
from .sedit import StationEditor, StationEditorMode
from .cscsveditor import CSCSVEditor
from .controls import LogItemPad, PropertyPanel, PDFuncEditor, ALWAYS_ONLINE, NetworkPanel, OAfter, VehicleTypeEditor


_L = LangLib.Load(__file__)
LOAD_FCS = "Fast CS"
LOAD_SCS = "Slow CS"
LOAD_GS = "Gas Station"
LOAD_NET = "Network"
LOAD_CSCSV = "CS CSV"
LOAD_PLG = "Plugins"
LOAD_GEN = "Instance"
    

class MainBox(Tk):
    def __OnPluginEnabledSet(self, itm:Tuple[Any,...]=(), v:str=""):
        plgs = self.sim_plglist.GetEnabledPlugins()
        self.sim_statistic.check_by_enabled_plugins(plgs)
        if self.state and self.state.sumo is None:
            self.sim_statistic.setEnabled("utn", True)
        else:
            self.sim_statistic.setEnabled("utn", False)
            self.sim_statistic["utn"] = False
        for p in plgs:
            if p in self.sim_statistic and not self.sim_statistic.getEnabled(p):
                self.sim_statistic[p] = False
    
    def __init__(self, to_open:str = ""):
        super().__init__()
        self.geometry("1200x750")
        self._Q = EventQueue(self)
        
        def proc_exception(e: Optional[Exception] = None):
            if e:
                self.setStatus(f"Error: {e}")
                traceback.print_exc()
                showerr(f"Error: {e}")
            else:
                self.setStatus(_L["STA_READY"])
       
        def on_CSGendone(ctl: StationEditor, e: Optional[Exception] = None,
                    warns:List[Tuple] = [], far_cnt = 0, scc_cnt = 0):
            ctl.btn_regen.config(state=NORMAL)
            proc_exception(e)

            if len(warns) == 0: return
            
            with open(f"{self.folder}/CS_generation_warnings.log", "w") as fh:
                for ln in warns:
                    if ln[0] == "far_poly":
                        fh.write(f"A polygon (center: {ln[1]:.1f},{ln[2]:.1f}) is far away ({ln[3]:.1f}m) from the road network.\n")
                    elif ln[0] == "scc_poly":
                        fh.write(f"A polygon (center: {ln[1]:.1f},{ln[2]:.1f}) is not neighbouring to an edge in the largest SCC and allowing passengers.\n")
                    elif ln[0] == "far_down":
                        fh.write(f"Point {ln[1]},{ln[2]} (XY: {ln[3]:.1f},{ln[4]:.1f}) is far away ({ln[5]:.1f}m) from the road network.\n")
                    elif ln[0] == "scc_down":
                        fh.write(f"The nearest edge of point {ln[1]},{ln[2]} (XY: {ln[3]:.1f},{ln[4]:.1f}) is not in the max SCC which allows passengers.\n")
                    elif ln[0] == "scc_name":
                        fh.write(f"Edge {ln[1]} disallows passenger vehicles.")

            text = f"Some warnings have been written in {self.folder}/CS_generation_warnings.log:"
            if far_cnt: 
                text += f"{far_cnt} CS(s) are abondoned since their distance to the nearest edge is greater than 200m."
            if scc_cnt: 
                if text != "": text += "\n"
                text += f"{far_cnt} CS(s) are abondoned since they are not in the largest strongly connected component or disallow passenger vehicles."
            showwarn(text)
        
        self._Q.register("CSGenDone", on_CSGendone)

        def on_VehGenDone(e: Optional[Exception] = None):
            self.btn_genveh.config(state = NORMAL)
            proc_exception(e)
        
        self._Q.register("VehGenDone", on_VehGenDone)

        def on_CSCSVDownloadDone(e: Optional[Exception] = None):
            proc_exception(e)
        
        self._Q.register("CSCSVDownloadDone", on_CSCSVDownloadDone)

        def on_TrafficGenLoaded():
            self._ldfrm.setText(LOAD_GEN, _L['DONE'])
        self._Q.register("TrafficGenLoaded", on_TrafficGenLoaded)

        self._Q.register("cvnetloaded", self.on_cvnet_loaded)

        self.folder:str = to_open
        self.state:Optional[FileDetectResult] = None
        self.tg:Optional[TrafficGenerator] = None
        self._win()

        self.menu = Menu(self)
        self.menuFile = Menu(self.menu, tearoff=False)
        self.menu.add_cascade(label=_L["MENU_PROJ"], menu=self.menuFile)
        self.menuFile.add_command(label=_L["MENU_OPEN"], command=self.openFolder, accelerator='Ctrl+O')
        self.bind("<Control-o>", lambda e: self.openFolder())
        self.menuFile.add_command(label=_L["MENU_SAVEALL"], command=self.save, accelerator="Ctrl+S")
        self.bind("<Control-s>", lambda e: self.save())
        self.menuFile.add_separator()
        self.menuFile.add_command(label=_L["MENU_EXIT"], command=self.onDestroy, accelerator='Ctrl+Q')
        self.bind("<Control-q>", lambda e: self.onDestroy())
        add_lang_menu(self.menu)
        self.config(menu=self.menu)
        self.rowconfigure(0, weight=1)
        self.columnconfigure(1, weight=1)

        self.panel_info = Frame(self, borderwidth=1, relief="solid")
        self.panel_info.grid(row=0, column=0, padx=3, pady=3, sticky="nsew")

        self.lb_infotitle = Label(self.panel_info, text = _L["BAR_PROJINFO"], background="white")
        self.lb_infotitle.grid(row=0, column=0, columnspan=2, padx=3, pady=3, sticky="nsew")

        self.lb_fcs_indicatif = Label(self.panel_info, text = _L["BAR_FCS"])
        self.lb_fcs_indicatif.grid(row=1, column=0, padx=3, pady=3)
        self.lb_fcs = Label(self.panel_info, text = _L["BAR_NONE"])
        self.lb_fcs.grid(row=1, column=1, padx=3, pady=3)

        self.lb_scs_indicatif = Label(self.panel_info, text = _L["BAR_SCS"])
        self.lb_scs_indicatif.grid(row=2, column=0, padx=3, pady=3)
        self.lb_scs = Label(self.panel_info, text = _L["BAR_NONE"])
        self.lb_scs.grid(row=2, column=1, padx=3, pady=3)

        self.lb_gs_indicatif = Label(self.panel_info, text = _L["BAR_GS"])
        self.lb_gs_indicatif.grid(row=3, column=0, padx=3, pady=3)
        self.lb_gs = Label(self.panel_info, text = _L["BAR_NONE"])
        self.lb_gs.grid(row=3, column=1, padx=3, pady=3)

        self.lb_grid_indicatif = Label(self.panel_info, text = _L["BAR_GRID"])
        self.lb_grid_indicatif.grid(row=4, column=0, padx=3, pady=3)
        self.lb_grid = Label(self.panel_info, text = _L["BAR_NONE"])
        self.lb_grid.grid(row=4, column=1, padx=3, pady=3)

        self.lb_net_indicatif = Label(self.panel_info, text = _L["BAR_RNET"])
        self.lb_net_indicatif.grid(row=5, column=0, padx=3, pady=3)
        self.lb_net = Label(self.panel_info, text = _L["BAR_NONE"])
        self.lb_net.grid(row=5, column=1, padx=3, pady=3)

        self.lb_veh_indicatif = Label(self.panel_info, text = _L["BAR_VEH"])
        self.lb_veh_indicatif.grid(row=6, column=0, padx=3, pady=3)
        self.lb_veh = Label(self.panel_info, text = _L["BAR_NONE"])
        self.lb_veh.grid(row=6, column=1, padx=3, pady=3)

        self.lb_plg_indicatif = Label(self.panel_info, text = _L["BAR_PLG"])
        self.lb_plg_indicatif.grid(row=7, column=0, padx=3, pady=3)
        self.lb_plg = Label(self.panel_info, text = _L["BAR_NONE"])
        self.lb_plg.grid(row=7, column=1, padx=3, pady=3)

        self.lb_cscsv_indicatif = Label(self.panel_info, text = _L["BAR_CSCSV"])
        self.lb_cscsv_indicatif.grid(row=8, column=0, padx=3, pady=3)
        self.lb_cscsv = Label(self.panel_info, text = _L["BAR_NONE"])
        self.lb_cscsv.grid(row=8, column=1, padx=3, pady=3)

        self.lb_gscsv_indicatif = Label(self.panel_info, text = _L["BAR_GSCSV"])
        self.lb_gscsv_indicatif.grid(row=9, column=0, padx=3, pady=3)
        self.lb_gscsv = Label(self.panel_info, text = _L["BAR_NONE"])
        self.lb_gscsv.grid(row=9, column=1, padx=3, pady=3)

        self.lb_node_type_indicatif = Label(self.panel_info, text = _L["BAR_NODETYPE"])
        self.lb_node_type_indicatif.grid(row=10, column=0, padx=3, pady=3)
        self.lb_node_type = Label(self.panel_info, text = _L["BAR_NONE"])
        self.lb_node_type.grid(row=10, column=1, padx=3, pady=3)

        self.lb_taz_type_indicatif = Label(self.panel_info, text = _L["BAR_TAZTYPE"])
        self.lb_taz_type_indicatif.grid(row=11, column=0, padx=3, pady=3)
        self.lb_taz_type = Label(self.panel_info, text = _L["BAR_NONE"])
        self.lb_taz_type.grid(row=11, column=1, padx=3, pady=3)

        self.lb_py_indicatif = Label(self.panel_info, text = _L["BAR_ADDON"])
        self.lb_py_indicatif.grid(row=12, column=0, padx=3, pady=3)
        self.lb_py = Label(self.panel_info, text = _L["BAR_NONE"])
        self.lb_py.grid(row=12, column=1, padx=3, pady=3)

        self.lb_osm_indicatif = Label(self.panel_info, text = _L["BAR_OSM"])
        self.lb_osm_indicatif.grid(row=13, column=0, padx=3, pady=3)
        self.lb_osm = Label(self.panel_info, text = _L["BAR_NONE"])
        self.lb_osm.grid(row=13, column=1, padx=3, pady=3)

        self.lb_poly_indicatif = Label(self.panel_info, text = _L["BAR_POLY"])
        self.lb_poly_indicatif.grid(row=14, column=0, padx=3, pady=3)
        self.lb_poly = Label(self.panel_info, text = _L["BAR_NONE"])
        self.lb_poly.grid(row=14, column=1, padx=3, pady=3)

        self.lb_poi_indicatif = Label(self.panel_info, text = _L["BAR_POI"])
        self.lb_poi_indicatif.grid(row=15, column=0, padx=3, pady=3)
        self.lb_poi = Label(self.panel_info, text = _L["BAR_NONE"])
        self.lb_poi.grid(row=15, column=1, padx=3, pady=3)

        self.lb_traffic_indicatif = Label(self.panel_info, text = _L["BAR_TRAFFIC"])
        self.lb_traffic_indicatif.grid(row=16, column=0, padx=3, pady=3)
        self.lb_traffic = Label(self.panel_info, text = _L["BAR_NONE"])
        self.lb_traffic.grid(row=16, column=1, padx=3, pady=3)

        self.tabs = Notebook(self)
        self.tabs.grid(row=0, column=1, padx=3, pady=3, sticky="nsew")

        self.tab_sim = Frame(self.tabs)
        self.sim_time = LabelFrame(self.tab_sim, text=_L["SIM_BASIC"])
        self.sim_time.pack(fill="x", expand=False)
        self.lb_start = Label(self.sim_time, text=_L["SIM_BEGT"])
        self.lb_start.grid(row=0, column=0, padx=3, pady=3, sticky="w")
        self.entry_start = Entry(self.sim_time, width=10)
        self.entry_start.insert(0, "0")
        self.entry_start.grid(row=0, column=1, padx=3, pady=3, sticky="w")

        self.lb_break = Label(self.sim_time, text=_L["SIM_BREAKT"])
        self.lb_break.grid(row=1, column=0, padx=3, pady=3, sticky="w")
        self.entry_break = Entry(self.sim_time, width=10)
        self.entry_break.insert(0, "172800")
        self.entry_break.grid(row=1, column=1, padx=3, pady=3, sticky="w")

        self.lb_end = Label(self.sim_time, text=_L["SIM_ENDT"])
        self.lb_end.grid(row=2, column=0, padx=3, pady=3, sticky="w")
        self.entry_end = Entry(self.sim_time, width=10)
        self.entry_end.insert(0, "172800")
        self.entry_end.grid(row=2, column=1, padx=3, pady=3, sticky="w")

        self.lb_step = Label(self.sim_time, text=_L["SIM_STEP"])
        self.lb_step.grid(row=3, column=0, padx=3, pady=3, sticky="w")
        self.entry_step = Entry(self.sim_time, width=10)
        self.entry_step.insert(0, "10")
        self.entry_step.grid(row=3, column=1, padx=3, pady=3, sticky="w")

        self.lb_seed = Label(self.sim_time, text=_L["SIM_SEED"])
        self.lb_seed.grid(row=4, column=0, padx=3, pady=3, sticky="w")
        self.entry_seed = Entry(self.sim_time, width=10)
        self.entry_seed.insert(0, "0")
        self.entry_seed.grid(row=4, column=1, padx=3, pady=3, sticky="w")

        #######################
        # Load State Options
        #######################
        self.sim_state_load_panel = Frame(self.sim_time)
        self.sim_state_load_panel.grid(row=0, column=2, padx=0, pady=0, sticky="w")

        self.sim_lb_state_load = Label(self.sim_state_load_panel, text=_L["SIM_STATE_LOAD_OPTIONS"])
        self.sim_lb_state_load.grid(row=0, column=0, padx=3, pady=3, sticky="w")

        self.sim_load_state = IntVar(self, 0)

        self.sim_cb_no_load_state = Radiobutton(self.sim_state_load_panel, text=_L["SIM_NO_LOAD_STATE"], 
            value=0, variable=self.sim_load_state, command=self.on_load_state_changed)
        self.sim_cb_no_load_state.grid(row=0, column=1, padx=3, pady=3, sticky="w")
        
        self.sim_cb_load_last_state = Radiobutton(self.sim_state_load_panel, text=_L["SIM_LOAD_LAST_STATE"],
            value=1, variable=self.sim_load_state, command=self.on_load_state_changed)
        self.sim_cb_load_last_state.grid(row=0, column=2, padx=3, pady=3, sticky="w")

        self.sim_cb_load_saved_state = Radiobutton(self.sim_state_load_panel, text=_L["SIM_LOAD_SAVED_STATE"],
            value=2, variable=self.sim_load_state, command=self.on_load_state_changed)
        self.sim_cb_load_saved_state.grid(row=0, column=3, padx=3, pady=3, sticky="w")

        #######################
        # Save State Options
        #######################
        self.sim_state_save_panel = Frame(self.sim_time)
        self.sim_state_save_panel.grid(row=1, column=2, padx=0, pady=0, sticky="w")
        
        self.sim_lb_state_save = Label(self.sim_state_save_panel, text=_L["SIM_STATE_SAVE_OPTIONS"])
        self.sim_lb_state_save.grid(row=0, column=0, padx=3, pady=3, sticky="w")

        self.sim_save_on_abort = BooleanVar(self, False)
        self.sim_cb_save_on_abort = Checkbutton(self.sim_state_save_panel, text=_L["SIM_SAVE_ON_ABORT"], variable=self.sim_save_on_abort)
        self.sim_cb_save_on_abort.grid(row=0, column=1, padx=3, pady=3, sticky="w")

        self.sim_save_on_finish = BooleanVar(self, False)
        self.sim_cb_save_on_finish = Checkbutton(self.sim_state_save_panel, text=_L["SIM_SAVE_ON_FINISH"], variable=self.sim_save_on_finish)
        self.sim_cb_save_on_finish.grid(row=0, column=2, padx=3, pady=3, sticky="w")

        self.sim_copy_state = BooleanVar(self, False)
        self.sim_cb_copy_state = Checkbutton(self.sim_state_save_panel, text=_L["SIM_COPY_STATE"], variable=self.sim_copy_state)
        self.sim_cb_copy_state.grid(row=0, column=3, padx=3, pady=3, sticky="w")

        #######################
        # Routing Options
        #######################
        self.sim_algo_panel = Frame(self.sim_time)
        self.sim_algo_panel.grid(row=2, column=2, padx=0, pady=0, sticky="w")

        self.ralgo = StringVar(self, "astar")
        self.lb_route_algo = Label(self.sim_algo_panel, text=_L["SIM_ROUTE_ALGO"])
        self.lb_route_algo.grid(row=0, column=0, padx=3, pady=3, sticky="w")
        self.combo_ralgo = Combobox(self.sim_algo_panel, textvariable=self.ralgo, values=[])
        self.combo_ralgo.grid(row=0, column=1, padx=3, pady=3, sticky="w")

        self.sim_add_veh_to_scs = BooleanVar(self, False)
        self.lb_add_veh_to_scs = Label(self.sim_algo_panel, text=_L["SIM_ADD_VEH_TO_SCS"])
        self.lb_add_veh_to_scs.grid(row=0, column=2, padx=3, pady=3, sticky="w")
        self.sim_cb_add_veh_to_scs = Checkbutton(self.sim_algo_panel, text=_L["SIM_ADD_VEH_TO_SCS"], variable=self.sim_add_veh_to_scs)
        self.sim_cb_add_veh_to_scs.grid(row=0, column=2, padx=3, pady=3, sticky="w")

        #######################
        # UXsim Options
        #######################
        self.sim_ux_options_panel = Frame(self.sim_time)
        self.sim_ux_options_panel.grid(row=3, column=2, padx=0, pady=0, sticky="w")
        
        self.sim_lb_ux = Label(self.sim_ux_options_panel, text=_L["SIM_UX_OPTIONS"])
        self.sim_lb_ux.grid(row=0, column=0, padx=3, pady=3, sticky="w")

        self.sim_ux_no_para = BooleanVar(self, False)
        self.sim_cb_ux_no_para = Checkbutton(self.sim_ux_options_panel, text=_L["SIM_UX_NO_PARA"], variable=self.sim_ux_no_para)
        self.sim_cb_ux_no_para.grid(row=0, column=1, padx=3, pady=3, sticky="w")

        self.sim_ux_show_info = BooleanVar(self, False)
        self.sim_cb_ux_show_info = Checkbutton(self.sim_ux_options_panel, text=_L["SIM_UX_SHOW_INFO"], variable=self.sim_ux_show_info)
        self.sim_cb_ux_show_info.grid(row=0, column=2, padx=3, pady=3, sticky="w")

        self.sim_ux_rand = BooleanVar(self, False)
        self.sim_cb_ux_rand = Checkbutton(self.sim_ux_options_panel, text=_L["SIM_UX_RAND"], variable=self.sim_ux_rand)
        self.sim_cb_ux_rand.grid(row=0, column=3, padx=3, pady=3, sticky="w")

        self.sim_ux_internal_step_len = StringVar(self, "None")
        self.sim_lb_ux_step = Label(self.sim_ux_options_panel, text=_L["SIM_UX_INTERNAL_STEP_LEN"])
        self.sim_lb_ux_step.grid(row=0, column=4, padx=3, pady=3, sticky="w")
        self.sim_entry_ux_step = Entry(self.sim_ux_options_panel, textvariable=self.sim_ux_internal_step_len, width=6)
        self.sim_entry_ux_step.grid(row=0, column=5, padx=3, pady=3, sticky="w")

        #######################
        # SUMO Options
        #######################
        self.sim_sumo_options_panel = Frame(self.sim_time)
        self.sim_sumo_options_panel.grid(row=4, column=2, padx=0, pady=0, sticky="w")

        self.sim_lb_sumo = Label(self.sim_sumo_options_panel, text=_L["SIM_SUMO_OPTIONS"])
        self.sim_lb_sumo.grid(row=0, column=0, padx=3, pady=3, sticky="w")

        self.sim_sumo_show = BooleanVar(self, False)
        self.sim_cb_sumo_show = Checkbutton(self.sim_sumo_options_panel, text=_L["SIM_SUMO_SHOW"], variable=self.sim_sumo_show)
        self.sim_cb_sumo_show.grid(row=0, column=1, padx=3, pady=3, sticky="w")

        self.sim_sumo_ignore_driving = BooleanVar(self, False)
        self.sim_cb_sumo_ignore_driving = Checkbutton(self.sim_sumo_options_panel, text=_L["SIM_SUMO_IGNORE_DRIVING"], variable=self.sim_sumo_ignore_driving)
        self.sim_cb_sumo_ignore_driving.grid(row=0, column=2, padx=3, pady=3, sticky="w")

        self.sim_sumo_raise_routing_error = BooleanVar(self, False)
        self.sim_cb_sumo_raise_routing_error = Checkbutton(self.sim_sumo_options_panel, text=_L["SIM_SUMO_RAISE_ROUTING_ERROR"], variable=self.sim_sumo_raise_routing_error)
        self.sim_cb_sumo_raise_routing_error.grid(row=0, column=3, padx=3, pady=3, sticky="w")

        self.sim_sumo_mesosim = BooleanVar(self, False)
        self.sim_cb_sumo_mesosim = Checkbutton(self.sim_sumo_options_panel, text=_L["SIM_SUMO_MESOSIM"], variable=self.sim_sumo_mesosim)
        self.sim_cb_sumo_mesosim.grid(row=0, column=4, padx=3, pady=3, sticky="w")

        self.sim_allow_scs_redirect = BooleanVar(self, False)
        self.sim_cb_allow_scs_redirect = Checkbutton(self.sim_sumo_options_panel, text=_L["SIM_ALLOW_SCS_REDIRECT"], variable=self.sim_allow_scs_redirect)
        self.sim_cb_allow_scs_redirect.grid(row=0, column=5, padx=3, pady=3, sticky="w")

        #######################
        # Integrated PDN / charging mode
        #######################
        self.sim_pdn = LabelFrame(self.tab_sim, text=_L["SIM_PDN_CONFIG"])
        self.sim_pdn.pack(fill="x", expand=False)

        self.sim_charging_mode = StringVar(self, "unordered")
        Label(self.sim_pdn, text=_L["SIM_CHARGING_MODE"]).grid(row=0, column=0, padx=3, pady=3, sticky="w")
        self.combo_charging_mode = Combobox(
            self.sim_pdn, textvariable=self.sim_charging_mode,
            values=list(CHARGING_MODES), state="readonly", width=14
        )
        self.combo_charging_mode.grid(row=0, column=1, padx=3, pady=3, sticky="w")

        def _pdn_entry(row:int, col:int, label_key:str, default:str, width:int=12):
            Label(self.sim_pdn, text=_L[label_key]).grid(row=row, column=col, padx=3, pady=3, sticky="w")
            e = Entry(self.sim_pdn, width=width)
            e.insert(0, default)
            e.grid(row=row, column=col + 1, padx=3, pady=3, sticky="w")
            return e

        def _pdn_combo(row:int, col:int, label_key:str, default:str, values, width:int=12):
            Label(self.sim_pdn, text=_L[label_key]).grid(row=row, column=col, padx=3, pady=3, sticky="w")
            cb = Combobox(self.sim_pdn, values=values, state="normal", width=width)
            cb.set(default)
            cb.grid(row=row, column=col + 1, padx=3, pady=3, sticky="w")
            return cb

        pdn_estimators = [
            Estimator.DistFlow.value,
            Estimator.LinDistFlow.value,
            Estimator.LinDistFlow2.value
        ]

        pdn_calculators = [
            Calculator.OpenDSS.value,
            Calculator.Newton.value,
            Calculator.NoneSolver.value
        ]

        pdn_solvers = ["CLARABEL", "OSQP", "CBC", "ECOS", "GUROBI"]

        self.entry_pdn_interval = _pdn_entry(0, 2, "SIM_PDN_INTERVAL", "300")
        self.entry_pdn_estimator = _pdn_combo(0, 4, "SIM_PDN_ESTIMATOR", "DistFlow", pdn_estimators)
        self.entry_pdn_calculator = _pdn_combo(0, 6, "SIM_PDN_CALCULATOR", "None", pdn_calculators)
        self.entry_pdn_mlrp = _pdn_entry(1, 0, "SIM_PDN_MLRP", "0.5")
        self.entry_pdn_source_bus = _pdn_entry(1, 2, "SIM_PDN_SOURCE_BUS", "")
        self.entry_pdn_dec_buses = _pdn_entry(1, 4, "SIM_PDN_DEC_BUSES", "%all%")
        self.entry_pdn_solver = _pdn_combo(1, 6, "SIM_PDN_SOLVER", "CLARABEL", pdn_solvers)
        self._pdn_previous_solver = self.entry_pdn_solver.get()
        self._pdn_estimator_var = StringVar(self, self.entry_pdn_estimator.get())
        self.entry_pdn_estimator.configure(textvariable=self._pdn_estimator_var)
        self._pdn_estimator_var.trace_add("write", self._sync_pdn_solver)
        self._sync_pdn_solver()
        self.entry_pdn_max_workers = _pdn_entry(2, 0, "SIM_PDN_MAX_WORKERS", "1")
        self.entry_v2g_online = _pdn_entry(2, 2, "SIM_V2G_ONLINE", "[]", width=28)
        self.sim_v2g_manual_fallback = BooleanVar(self, False)
        self.sim_cb_v2g_manual_fallback = Checkbutton(
            self.sim_pdn, text=_L["SIM_V2G_MANUAL_FALLBACK"],
            variable=self.sim_v2g_manual_fallback
        )
        self.sim_cb_v2g_manual_fallback.grid(row=2, column=4, columnspan=4, padx=3, pady=3, sticky="w")

        #######################
        # Plugins
        #######################
        self.sim_plugins = LabelFrame(self.tab_sim, text=_L["SIM_PLUGIN"])
        self.sim_plglist = PluginEditor(self.sim_plugins, self.__OnPluginEnabledSet)
        self.sim_plglist.pack(fill="both", expand=True)
        self.sim_plugins.pack(fill="x", expand=False)
        self.sim_plglist.setOnSave(self.savePlugins())
        self.sim_plglist.AfterFunc = self.__OnPluginEnabledSet

        self.sim_statistic = LogItemPad(self.tab_sim, _L["SIM_STAT"],self.sim_plglist.sta_pool)
        self.sim_statistic["ev"] = False
        self.sim_statistic.pack(fill="x", expand=False)
        self.__OnPluginEnabledSet()

        self.sim_btn = Button(self.tab_sim, text=_L["SIM_START"], command=self.simulate)
        self.sim_btn.pack(anchor="w", padx=3, pady=3)
        self.tabs.add(self.tab_sim, text=_L["TAB_SIM"])

        self.tab_CsCsv = Frame(self.tabs)
        self.CsCsv_editor = CSCSVEditor(self.tab_CsCsv, self.CSCSVDownloadWorker, self.GSCSVDownloadWorker)
        self.CsCsv_editor.pack(fill="both", expand=True)
        self.tabs.add(self.tab_CsCsv, text=_L["TAB_CSCSV"])

        self.tab_FCS = Frame(self.tabs)
        self.FCS_editor = StationEditor(self.tab_FCS, self.generateCS, StationEditorMode.FCS)
        self.FCS_editor.pack(fill="both", expand=True)
        self.tabs.add(self.tab_FCS, text=_L["TAB_FCS"])

        self.tab_SCS = Frame(self.tabs)
        self.SCS_editor = StationEditor(self.tab_SCS, self.generateCS, StationEditorMode.SCS)
        self.SCS_editor.pack(fill="both", expand=True)
        self.tabs.add(self.tab_SCS, text=_L["TAB_SCS"])

        self.tab_GS = Frame(self.tabs)
        self.GS_editor = StationEditor(self.tab_GS, self.generateCS, StationEditorMode.GS)
        self.GS_editor.pack(fill="both", expand=True)
        self.tabs.add(self.tab_GS, text=_L["TAB_GS"])

        self.tab_Net = Frame(self.tabs)
        self.cv_net = NetworkPanel(self.tab_Net)
        self.cv_net.pack(fill=BOTH, expand=True)
        self.panel_net = LabelFrame(self.tab_Net, text=_L["RNET_TITLE"])
        self.lb_gridsave = Label(self.panel_net, text=_L["NOT_OPEN"])
        self.lb_gridsave.pack(side='left',padx=3,pady=3, anchor='w')
        def on_saved_changed(saved:bool):
            if saved:
                self.lb_gridsave.config(text=_L["SAVED"],foreground="green")
            else:
                self.lb_gridsave.config(text=_L["UNSAVED"],foreground="red")
        self.cv_net.save_callback = on_saved_changed
        self.btn_savegrid = Button(self.panel_net, text=_L["SAVE_GRID"], command=self.save)
        self.btn_savegrid.pack(side='left',padx=3,pady=3, anchor='w')
        self.lb_puvalues = Label(self.panel_net, text=_L["PU_VALS"].format('Null','Null'))
        self.lb_puvalues.pack(side='left',padx=3,pady=3, anchor='w')
        self.btn_savenetfig = Button(self.panel_net, text=_L["RNET_SAVE"], command=self.netsave)
        self.btn_savenetfig.pack(side="right", padx=3, pady=3, anchor="e")
        self.btn_draw = Button(self.panel_net, text=_L["RNET_DRAW"], command=self.draw)
        self.btn_draw.pack(side="right", padx=3, pady=3, anchor="e")
        self.entry_Ledges = Entry(self.panel_net)
        self.entry_Ledges.pack(side="right", padx=3, pady=3, anchor="e")
        self.lb_Ledges = Label(self.panel_net, text=_L["RNET_EDGES"])
        self.lb_Ledges.pack(side="right", padx=3, pady=3, anchor="e")
        
        self.panel_net.pack(fill="x", expand=False, anchor="s")
        self.tabs.add(self.tab_Net, text=_L["TAB_RNET"])

        self.tab_Veh = Frame(self.tabs)
        self.fr_veh_basic = LabelFrame(self.tab_Veh,text=_L["VEH_BASIC"])
        self.fr_veh_basic.pack(fill="x", expand=False)
        self.lb_carcnt = Label(self.fr_veh_basic, text=_L["VEH_COUNT"])
        self.lb_carcnt.grid(row=0, column=0, padx=3, pady=3, sticky="w")
        self.entry_carcnt = Entry(self.fr_veh_basic)
        self.entry_carcnt.insert(0, "10000")
        self.entry_carcnt.grid(row=0, column=1, padx=3, pady=3, sticky="w")
        self.lb_daycnt = Label(self.fr_veh_basic, text=_L["VEH_DAY_COUNT"])
        self.lb_daycnt.grid(row=1, column=0, padx=3, pady=3, sticky="w")
        self.entry_daycnt = Entry(self.fr_veh_basic)
        self.entry_daycnt.insert(0, "7")
        self.entry_daycnt.grid(row=1, column=1, padx=3, pady=3, sticky="w")
        self.lb_v2gprop = Label(self.fr_veh_basic, text=_L["VEH_V2GPROP"])
        self.lb_v2gprop.grid(row=2, column=0, padx=3, pady=3, sticky="w")
        self.entry_v2gprop = Entry(self.fr_veh_basic)
        self.entry_v2gprop.insert(0, "1.00")
        self.entry_v2gprop.grid(row=2, column=1, padx=3, pady=3, sticky="w")
        self.lb_v2gprop_info = Label(self.fr_veh_basic, text=_L["VEH_V2GPROP_INFO"])
        self.lb_v2gprop_info.grid(row=2, column=2, padx=3, pady=3, sticky="w")
        self.lb_carseed = Label(self.fr_veh_basic, text=_L["VEH_SEED"])
        self.lb_carseed.grid(row=3, column=0, padx=3, pady=3, sticky="w")
        self.entry_carseed = Entry(self.fr_veh_basic)
        self.entry_carseed.insert(0, "0")
        self.entry_carseed.grid(row=3, column=1, padx=3, pady=3, sticky="w")

        self.veh_type_editor = VehicleTypeEditor(self.tab_Veh)
        self.veh_type_editor.tree["height"] = 8
        self.veh_type_editor.pack(fill="x", expand=False, pady=6)

        self.veh_pars = PropertyPanel(self.tab_Veh, {
            "Omega":repr(PDUniform(5.0, 10.0)),
            "KRel":repr(PDUniform(1.0, 1.2)),
            "KSC":repr(PDUniform(0.4, 0.6)),
            "KFC":repr(PDUniform(0.2, 0.25)),
            "KV2G":repr(PDUniform(0.65, 0.75)),
        }, ConfigItemDict((
            ConfigItem("Omega", EditMode.PDFUNC, _L["VEH_OMEGA_DESC"]),
            ConfigItem("KRel", EditMode.PDFUNC, _L["VEH_KREL_DESC"]),
            ConfigItem("KSC", EditMode.PDFUNC, _L["VEH_KSC_DESC"]),
            ConfigItem("KFC", EditMode.PDFUNC, _L["VEH_KFC_DESC"]),
            ConfigItem("KV2G", EditMode.PDFUNC, _L["VEH_KV2G_DESC"]),
        )))
        self.veh_pars.tree["height"] = 5
        self.veh_pars.pack(fill="x", expand=False, pady=10)

        self.veh_gen_src = IntVar(self, 0)
        self.fr_veh_src = LabelFrame(self.tab_Veh,text=_L["VEH_ODSRC"])
        self.fr_veh_src.pack(fill="x", expand=False)
        self.rb_veh_src0 = Radiobutton(self.fr_veh_src, text=_L["VEH_ODAUTO"], value=0, variable=self.veh_gen_src)
        self.rb_veh_src0.grid(row=0, column=0, padx=3, pady=3, sticky="w")
        self.rb_veh_src1 = Radiobutton(self.fr_veh_src, text=_L["VEH_ODTYPE"], value=1, variable=self.veh_gen_src)
        self.rb_veh_src1.grid(row=0, column=1, padx=3, pady=3, sticky="w")
        self.rb_veh_src2 = Radiobutton(self.fr_veh_src, text=_L["VEH_ODPOLY"], value=2, variable=self.veh_gen_src)
        self.rb_veh_src2.grid(row=0, column=2, padx=3, pady=3, sticky="w")

        self.btn_genveh = Button(self.tab_Veh, text=_L["VEH_GEN"], command=self.generateVeh)
        self.btn_genveh.pack(anchor="w")
        self.tabs.add(self.tab_Veh, text=_L["TAB_VEH"])

        self.sbar = Label(self, text=_L["STA_READY"], anchor="w")
        self.sbar.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.protocol("WM_DELETE_WINDOW", self.onDestroy)

        if self.folder != "":
            self.after(200, self._load)
    
    def on_load_state_changed(self):
        val = self.sim_load_state.get()
        s = NORMAL if val == 0 else DISABLED
        self.entry_start.config(state=s)
        # self.entry_break.config(state=s) # break time is always editable
        self.entry_end.config(state=s)
        self.entry_step.config(state=s)
        self.entry_seed.config(state=s)
        self.combo_ralgo.config(state=s)
        self.sim_cb_ux_no_para.config(state=s)
        self.sim_cb_ux_show_info.config(state=s)
    
    def netsave(self):
        ret = filedialog.asksaveasfilename(
            defaultextension=".eps",
            filetypes=[
                (_L["EXT_EPS"],".eps"),             
            ]
        )
        if ret == "": return
        try:
            self.cv_net.savefig(ret)
        except RuntimeError:
            showerr(_L["RNET_SAVE_ERR"])
            return
        self.setStatus("Figure saved")

    def veh_par_edit(self, var:StringVar):
        def _f():
            e = PDFuncEditor(var)
            e.wait_window()
        return _f

    @property
    def saved(self):
        return self.sim_plglist.saved and self.FCS_editor.saved and self.SCS_editor.saved and self.cv_net.saved

    def get_ux_step(self) -> Optional[int]:
        ux_step = self.sim_ux_internal_step_len.get().strip()
        if ux_step.lower() == "none" or ux_step == "":
            ux_step = None
        else:
            ux_step = try_int(ux_step, "UX internal step length")
        return ux_step
    
    def _save_v2simcfg(self, logs:Optional[List[str]] = None):
        if not self.folder:
            return
        if logs is None:
            logs = [
                x for x in ("fcs", "scs", "gs", "ev", "gen", "bus", "line", "pvw", "ess", "utn")
                if self.sim_statistic[x]
            ]
        online = ast.literal_eval(self.entry_v2g_online.get().strip() or "[]")
        assert isinstance(online, list), "V2G online ranges must be a list"
        for r in online:
            assert isinstance(r, (list, tuple)) and len(r) == 2, "Each V2G online range must be [start, end]"

        vcfg = V2SimConfig(
            start_time=try_int(self.entry_start.get(), "start time"),
            break_time=try_int(self.entry_break.get(), "break time"),
            end_time=try_int(self.entry_end.get(), "end time"),
            traffic_step=try_int(self.entry_step.get(), "time step"),
            seed=try_int(self.entry_seed.get(), "random seed"),
            routing_method=self.ralgo.get(),
            load_state=self.sim_load_state.get(),
            save_state_on_abort=self.sim_save_on_abort.get(),
            save_state_on_finish=self.sim_save_on_finish.get(),
            copy_state=self.sim_copy_state.get(),
            visualize=self.sim_sumo_show.get(),
            ux_no_para=self.sim_ux_no_para.get(),
            ux_show_info=self.sim_ux_show_info.get(),
            ux_rand=self.sim_ux_rand.get(),
            ux_internal_step_len=self.get_ux_step(),
            sumo_ignore_driving=self.sim_sumo_ignore_driving.get(),
            sumo_raise_routing_error=self.sim_sumo_raise_routing_error.get(),
            sumo_mesosim=self.sim_sumo_mesosim.get(),
            stats=logs,
            allow_scs_redirect=self.sim_allow_scs_redirect.get(),
            add_veh_to_scs=self.sim_add_veh_to_scs.get(),
            charging_mode=self.sim_charging_mode.get().strip().lower(),
            pdn_interval=try_int(self.entry_pdn_interval.get(), "PDN interval"),
            v2g_online=[tuple(r) for r in online],
            pdn_estimator=self.entry_pdn_estimator.get().strip(),
            pdn_calculator=self.entry_pdn_calculator.get().strip(),
            pdn_mlrp=float(self.entry_pdn_mlrp.get()),
            pdn_source_bus=self.entry_pdn_source_bus.get().strip(),
            pdn_dec_buses=self.entry_pdn_dec_buses.get().strip(),
            pdn_solver=self.entry_pdn_solver.get().strip(),
            pdn_max_workers=try_int(self.entry_pdn_max_workers.get(), "PDN max workers"),
            v2g_manual_fallback_to_v2g=self.sim_v2g_manual_fallback.get(),
        )
        vcfg.save(self.folder + "/preferences.v2simcfg")

    def save(self):
        if not self.sim_plglist.saved: self.sim_plglist.save()
        if not self.FCS_editor.saved: self.FCS_editor.save()
        if not self.SCS_editor.saved: self.SCS_editor.save()
        if not self.cv_net.saved: self.saveNet()
        self._save_v2simcfg()
    
    def get_default_grid_path(self) -> str:
        return str(Path(self.folder) / Path(self.folder).name) + ".grid.xml"
    
    def get_default_roadnet_path(self) -> str:
        return str(Path(self.folder) / Path(self.folder).name) + ".net.xml"
    
    def saveNet(self):
        assert self.state is not None
        if self.state.grid:
            gpath = self.state.grid
            os.remove(gpath)
            if not gpath.lower().endswith(".xml"):
                gpath = self.get_default_grid_path()
        else:
            gpath = self.get_default_grid_path()
        if self.state.net:
            npath = self.state.net
            if not npath.lower().endswith(".xml"):
                npath = self.get_default_roadnet_path()
        else:
            npath = self.get_default_roadnet_path()
        self.cv_net.save(gpath, npath)
        
    def onDestroy(self):
        if not self.saved:
            ret = MB.askyesnocancel(_L["MB_INFO"], _L["MB_EXIT_SAVE"])
            if ret is None: return
            if ret: self.save()
        self.destroy()

    @errwrapper
    def simulate(self):
        if not self.__checkFolderOpened(): return
        start = try_int(self.entry_start.get(), "start time")
        assert start >= 0, "Start time must be non-negative integer"
        break_at = try_int(self.entry_break.get(), "break time")
        assert break_at > start, "Break time must be greater than start time"
        end = try_int(self.entry_end.get(), "end time")
        assert end >= break_at, "End time must be greater than or equal to break time"
        step = try_int(self.entry_step.get(), "time step")
        assert step > 0, "Time step must be positive integer"
        seed = try_int(self.entry_seed.get(), "random seed")
        assert self.state, "No project loaded"
        assert "scs" in self.state, "No SCS loaded"
        assert "fcs" in self.state, "No FCS loaded"
        assert "veh" in self.state, "No vehicles loaded"

        logs = []
        for x in ("fcs","scs","gs","ev","gen","bus","line","pvw","ess","utn"):
            if self.sim_statistic[x]:
                logs.append(x)
        assert logs, _L["NO_STA"]

        if not self.saved:
            if not MB.askyesno(_L["MB_INFO"],_L["MB_SAVE_AND_SIM"]): return
            self.save()
        
        # Save project preferences and integrated PDN configuration.
        self._save_v2simcfg(logs)
        
        if self.sim_load_state.get() == 0:
            cmd_load_state = ""
        elif self.sim_load_state.get() == 1:
            cmd_load_state = "--load-last-state"
        else:
            cmd_load_state = f'--initial-state="{self.folder}/saved_state"'
        commands = [sys.executable,
                    str(V2SIM_DIR / "app" / "sim_single.py"),
                    f'-d="{self.folder}"', 
                    f"-b={start}", 
                    f"--break-at={self.entry_break.get()}",
                    f"-e={end}", 
                    f"-l={step}", 
                    "-log", ','.join(logs),
                    "--seed", str(seed),
                    cmd_load_state,
                    "--save-on-abort" if self.sim_save_on_abort.get() else "",
                    "--save-on-finish" if self.sim_save_on_finish.get() else "",
                    "--copy-state-to-proj" if self.sim_copy_state.get() else "",
                    "--route-algo", self.ralgo.get(),
                    "--uxsim-no-parallel" if self.sim_ux_no_para.get() else "",
                    "--uxsim-show-info" if self.sim_ux_show_info.get() else "",
                    "--uxsim-randomize" if self.sim_ux_rand.get() else "",
                    "--sumo-ignore-driving" if self.sim_sumo_ignore_driving.get() else "",
                    "--sumo-raise-routing-error" if self.sim_sumo_raise_routing_error.get() else "",
                    "--sumo-mesosim" if self.sim_sumo_mesosim.get() else "",
                    "--allow-scs-redirect" if self.sim_allow_scs_redirect.get() else "",
                    "--add-veh-to-scs" if self.sim_add_veh_to_scs.get() else "",
                ]
        ux_step = self.get_ux_step()
        if ux_step is not None:
            commands.append(f"--uxsim-step")
            commands.append(f"{ux_step}")
        commands = [c for c in commands if c != ""] # remove empty strings
        if self.state.sumo:
            visualize = self.sim_sumo_show.get()
            import platform, v2sim.sim.win_vis
            if platform.system() == "Windows":
                with open(v2sim.sim.win_vis.__file__,"w") as f:
                    f.write(f"WINDOWS_VISUALIZE = {visualize}")
            else:
                if visualize: commands.append("--show")
        self.destroy()
        try:
            subprocess.run(commands)
        except KeyboardInterrupt:
            pass
        

    def savePlugins(self):
        def _save(data:List[tuple]):
            if not self.__checkFolderOpened():
                return False
            self.setStatus(_L["SAVE_PLG"])
            if self.state and "plg" in self.state:
                filename = self.state["plg"]
            else:
                filename = self.folder + "/plugins.plg.xml"
            try:
                self.sim_plglist.save_xml(filename, data)
            except Exception as e:
                self.setStatus(f"Error: {e}")
                traceback.print_exc()
                showerr(f"Error saving plugins: {e}")
                return False
            self.setStatus("Plugins saved")
            return True
        return _save
    
    def __checkFolderOpened(self):
        if not self.folder:
            showerr(_L["PROJ_NO_OPEN"])
            return False
        return True
    
    def _load_tg(self, after:OAfter=None):
        try:
            self.tg = TrafficGenerator(self.folder)
            if self.state and self.state.vtypes:
                self.veh_type_editor.load(self.state.vtypes, is_global=False)
            else:
                self.veh_type_editor.load(str(Path(DEFAULT_CNAME) / "vtypes.xml"), is_global=True)
        except Exception as e:
            traceback.print_exc()
            showerr(f"Error loading traffic generator: {e}")
            self.tg = None
        else:
            if after: after()
    
    def _load(self, loads:Optional[List[str]] = None, async_:bool = True):
        if not self.folder:
            showerr("No project folder selected")
            return
        if loads is None: loads = [
            LOAD_GEN, LOAD_FCS, LOAD_SCS, LOAD_GS,LOAD_CSCSV, LOAD_NET, LOAD_PLG
        ]
        self._ldfrm = LoadingBox(loads, self._Q)
        self.update()
        self.after(100, self.__load_part2, set(loads), async_)
    
    def __load_part2(self, loads:Set[str], async_:bool):
        self.state = res = DetectFiles(self.folder)
        self.title(f"{_L['TITLE']} - {Path(self.folder).name}")
        self.update()

        if LOAD_NET in loads:
            self.cv_net.clear()
            self._load_network(self.tabs.select(),
                lambda: self._ldfrm.setText(LOAD_NET, _L['DONE']))
        
        self.update()
        
        # Load traffic generator
        if LOAD_GEN in loads:
            self._Q.submit("TrafficGenLoaded", self._load_tg)

        self.update()

        # Load FCS
        if LOAD_FCS in loads:
            self._load_fcs(lambda: self._ldfrm.setText(LOAD_FCS, _L['DONE']))

        self.update()

        # Load SCS
        if LOAD_SCS in loads:
            self._load_scs(lambda: self._ldfrm.setText(LOAD_SCS, _L['DONE']))
        
        self.update()

        # Load GS
        if LOAD_GS in loads:
            self._load_gs(lambda: self._ldfrm.setText(LOAD_GS, _L['DONE']))

        self.update()

        # Load CSCSV
        if LOAD_CSCSV in loads:
            self._load_cscsv(lambda: self._ldfrm.setText(LOAD_CSCSV, _L['DONE']))
        
        self.update()

        # Load plugins
        if LOAD_PLG in loads:
            self._load_plugins()
            self._ldfrm.setText(LOAD_PLG,_L['DONE'])
        
        self.update()

        self.rb_veh_src2.configure(state="normal" if "poly" in res else "disabled")
        self.rb_veh_src1.configure(state="normal" if "taz" in res else "disabled")
        
        self.state = res = DetectFiles(self.folder)

        # This load may only refresh downloaded station locations. Update the
        # generation options of every editor, even when station XML is not reloaded.
        for editor in (self.FCS_editor, self.SCS_editor):
            editor.setCSCSV(bool(res.cscsv))
        self.GS_editor.setCSCSV(bool(res.gscsv))
        for editor in (self.FCS_editor, self.SCS_editor, self.GS_editor):
            editor.setSimulator(is_sumo=bool(res.sumo))

        self.update()

        def setText(lb:Label, itm:str, must:bool = False):
            if itm in res:
                lb.config(text=Path(res[itm]).name, foreground="black")
            else:
                lb.config(text="None", foreground="red" if must else "black")
        
        setText(self.lb_fcs, "fcs")
        setText(self.lb_scs, "scs")
        setText(self.lb_gs, "gs")
        setText(self.lb_grid, "grid")
        setText(self.lb_net, "net", True)
        setText(self.lb_veh, "veh", True)
        setText(self.lb_plg, "plg")
        setText(self.lb_py, "py")
        setText(self.lb_node_type, "node_type")
        setText(self.lb_taz_type, "taz_type")
        setText(self.lb_osm, "osm")
        setText(self.lb_poly, "poly")
        setText(self.lb_poi, "poi")
        setText(self.lb_cscsv, "cscsv")
        setText(self.lb_gscsv, "gscsv")
        self.lb_traffic.config(text="SUMO" if res.sumo else "UXsim")

        self.update()
        
        if self.state.pref:
            # Load preference
            vcfg = V2SimConfig.load(self.state.pref)
            self.entry_start.delete(0, END)
            self.entry_start.insert(0, str(vcfg.start_time))
            self.entry_break.delete(0, END)
            self.entry_break.insert(0, str(vcfg.break_time))
            self.entry_end.delete(0, END)
            self.entry_end.insert(0, str(vcfg.end_time))
            self.entry_step.delete(0, END)
            self.entry_step.insert(0, str(vcfg.traffic_step))
            self.entry_seed.delete(0, END)
            self.entry_seed.insert(0, str(vcfg.seed))
            self.ralgo.set(vcfg.routing_method)
            self.sim_load_state.set(vcfg.load_state)
            self.on_load_state_changed()
            self.sim_save_on_finish.set(vcfg.save_state_on_finish)
            self.sim_save_on_abort.set(vcfg.save_state_on_abort)
            self.sim_copy_state.set(vcfg.copy_state)
            self.sim_ux_no_para.set(vcfg.ux_no_para)
            self.sim_ux_show_info.set(vcfg.ux_show_info)
            self.sim_ux_rand.set(vcfg.ux_rand)
            self.sim_sumo_ignore_driving.set(vcfg.sumo_ignore_driving)
            self.sim_sumo_raise_routing_error.set(vcfg.sumo_raise_routing_error)
            self.sim_sumo_mesosim.set(vcfg.sumo_mesosim)
            self.sim_sumo_show.set(vcfg.visualize)
            self.sim_charging_mode.set(vcfg.charging_mode)

            def _set_entry(entry:Entry, value):
                entry.delete(0, END)
                entry.insert(0, str(value))

            _set_entry(self.entry_pdn_interval, vcfg.pdn_interval)
            self.entry_pdn_estimator.set(vcfg.pdn_estimator)
            _set_entry(self.entry_pdn_calculator, vcfg.pdn_calculator)
            _set_entry(self.entry_pdn_mlrp, vcfg.pdn_mlrp)
            _set_entry(self.entry_pdn_source_bus, vcfg.pdn_source_bus)
            _set_entry(self.entry_pdn_dec_buses, vcfg.pdn_dec_buses)
            self.entry_pdn_solver.set(vcfg.pdn_solver)
            self._sync_pdn_solver()
            _set_entry(self.entry_pdn_max_workers, vcfg.pdn_max_workers)
            _set_entry(self.entry_v2g_online, repr(vcfg.v2g_online))
            self.sim_v2g_manual_fallback.set(vcfg.v2g_manual_fallback_to_v2g)
            if vcfg.stats:
                for x in vcfg.stats:
                    if x in self.sim_statistic:
                        if self.sim_statistic.getEnabled(x): self.sim_statistic[x] = True
                    else:
                        showerr(_L["UKN_STA_TYPE"].format(x, ', '.join(self.sim_statistic.keys())))
        
        self.sim_cb_load_last_state.configure(state="normal" if self.state.last_result_state else "disabled")
        self.sim_cb_load_saved_state.configure(state="normal" if self.state.saved_state else "disabled")

        self.update()

        if self.state.sumo:
            self.combo_ralgo.config(values=["CH", "dijkstra", "astar", "CHWrapper"])
            self._set_uxsim_panel_enabled(False)
            self._set_sumo_panel_enabled(True)
        else:
            self.combo_ralgo.config(values=["dijkstra", "astar"])
            self._set_uxsim_panel_enabled(True)
            self._set_sumo_panel_enabled(False)
            
        self.setStatus(_L["STA_READY"])
        
        if len(loads) == 0: self._ldfrm.destroy()
    
    def _sync_pdn_solver(self, *_):
        solver = self.entry_pdn_solver
        if self.entry_pdn_estimator.get().strip() == Estimator.LinDistFlow2.value:
            if str(solver.cget("state")) != "disabled":
                self._pdn_previous_solver = solver.get()
            solver.set("SCIPY")
            solver.configure(state="disabled")
        elif str(solver.cget("state")) == "disabled":
            solver.configure(state="normal")
            solver.set(self._pdn_previous_solver)

    def _set_uxsim_panel_enabled(self, val:bool):
        state = NORMAL if val else DISABLED
        for widget in self.sim_ux_options_panel.children.values():
            assert isinstance(widget, (Checkbutton, Label, Entry))
            widget.config(state=state)
    
    def _set_sumo_panel_enabled(self, val:bool):
        state = NORMAL if val else DISABLED
        for widget in self.sim_sumo_options_panel.children.values():
            assert isinstance(widget, (Checkbutton, Label, Entry))
            widget.config(state=state)
    
    def _load_plugins(self):
        plg_set:Set[str] = set()
        plg_enabled_set:Set[str] = set()

        self.sim_plglist.clear()
        assert self.state is not None
        if self.state.plg:
            et = ReadXML(self.state.plg)
            if et is None:
                showerr(_L["ERR_LOAD_PLG"])
                return
            rt = et.getroot()
            if rt is None:
                showerr(_L["ERR_LOAD_PLG"])
                return
            for p in rt:
                try:
                    plg_type = self.sim_plglist.plg_pool.GetPluginType(p.tag.lower())
                except KeyError:
                    plg_list = ', '.join(self.sim_plglist.plg_pool.GetAllPlugins().keys())
                    showerr(_L["UKN_PLG_TYPE"].format(p.tag, plg_list))
                    continue
                assert issubclass(plg_type, PluginBase), "Plugin type is not a subclass of PluginBase"

                attr = plg_type.ElemShouldHave().default_value_dict()
                plg_set.add(p.tag.lower())

                # Check online attribute
                olelem = p.find("online")
                if olelem is not None:
                    ol_str = RangeList(olelem)
                    p.remove(olelem)
                else: ol_str = ALWAYS_ONLINE

                # Check enabled attribute
                enabled = p.attrib.pop("enabled", SIM_YES)
                if enabled.upper() != SIM_NO:
                    enabled = SIM_YES
                    plg_enabled_set.add(p.tag.lower())
                
                # Check interval attribute
                intv = p.attrib.pop("interval")
                attr.update(p.attrib)
                self.sim_plglist.add(p.tag, intv, enabled, ol_str, attr, p)

        if not self.state.plg:
            self.sim_plglist.save()
        
        self.__OnPluginEnabledSet()
        
    def _load_fcs(self, afterx:OAfter = None):
        assert self.state is not None
        def after():
            assert self.state is not None
            v = "fcs" in self.state
            self.sim_statistic["fcs"]=v
            self.sim_statistic.setEnabled("fcs", v)
            self.FCS_editor.setPoly("poly" in self.state)
            self.FCS_editor.setCSCSV("cscsv" in self.state)
            if afterx: afterx()
        if self.state.fcs:
            self.FCS_editor._Q.setcallback("loaded", after)
            self.FCS_editor.load(self.state.fcs)
        else:
            self.FCS_editor.clear()
            after()
        
    def _load_scs(self, afterx:OAfter=None):
        assert self.state is not None
        def after():
            assert self.state is not None
            v = "scs" in self.state
            self.sim_statistic["scs"] = v
            self.sim_statistic.setEnabled("scs", v)
            self.SCS_editor.setPoly("poly" in self.state)
            self.SCS_editor.setCSCSV("cscsv" in self.state)
            if afterx: afterx()
        if self.state.scs:
            self.SCS_editor._Q.setcallback("loaded", after)
            self.SCS_editor.load(self.state.scs)
        else:
            self.SCS_editor.clear()
            after()

    def _load_gs(self, afterx:OAfter=None):
        assert self.state is not None
        def after():
            assert self.state is not None
            v = "gs" in self.state
            self.sim_statistic["gs"] = v
            self.sim_statistic.setEnabled("gs", v)
            self.GS_editor.setCSCSV("gscsv" in self.state)
            if afterx: afterx()
        if self.state.gs:
            self.GS_editor._Q.setcallback("loaded", after)
            self.GS_editor.load(self.state.gs)
        else:
            self.GS_editor.clear()
            after()
    
    def _load_cscsv(self, after:OAfter = None):
        assert self.state is not None
        files = []
        if self.state.cscsv: files.append(self.state.cscsv)
        if self.state.gscsv: files.append(self.state.gscsv)
        if len(files) > 0:
            if after: self.CsCsv_editor._Q.setcallback("loaded", after)
            self.CsCsv_editor.load(files)
        else:
            self.CsCsv_editor.clear()
            if after: after()
    
    def _load_network(self, tab_ret, after:OAfter = None):
        if self.state and self.state.net:
            self.tabs.select(self.tab_Net)
            time.sleep(0.01)
            self.tabs.select(tab_ret)
            self.lb_gridsave.config(text = _L["SAVED"], foreground="green")
            
            assert self.state is not None

            def __el(state: FileDetectResult, after:OAfter=None):
                assert state.net is not None
                el = RoadNet.load(state.net)

                # 若 grid 文件不存在，则基于路网生成
                if state.grid is None:
                    from v2sim.gen import generate_distribution_grid, GridGenerationConfig
                    grid_path = self.get_default_grid_path()
                    # 根据路网节点数调整配置
                    bus_count = min(10, len(el.nodes) - 1)
                    if bus_count < 2:
                        bus_count = 2
                    feeder_count = min(1, bus_count // 2)
                    if feeder_count < 1:
                        feeder_count = 1
                    config = GridGenerationConfig(
                        bus_count=bus_count,
                        feeder_count=feeder_count
                    )
                    generate_distribution_grid(el, grid_path, config)
                    state.grid = grid_path

                pdn = PowerGrid.fromFile(state.grid, external_proj=el.getProjectorOrNone()) if state.grid else None
                return el, pdn, after
            
            self._Q.submit("cvnetloaded", __el, self.state, after)

    def on_cvnet_loaded(self, el:RoadNet, pdn:Optional[PowerGrid]=None, after:OAfter=None):
        if pdn:
            self.cv_net.setGrid(pdn)
            self.lb_puvalues.configure(text=_L["PU_VALS"].format(pdn.Ub, pdn.Sb_MVA))
        self.cv_net.setRoadNet(el, after = after)
        if self.state and self.state.grid:
            self.lb_grid.config(text=Path(self.state.grid).name, foreground="black")
        else:
            self.lb_grid.config(text="None", foreground="red")

    def openFolder(self):
        # Do not create project directories relative to the process working directory:
        # it may be a protected location (e.g. Program Files on Windows).
        init_dir = Path.home() / "v2sim_cases"
        try:
            init_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            showerr(f"Cannot access default project directory {init_dir}: {e}")
            return
        folder = filedialog.askdirectory(initialdir=str(init_dir),mustexist=True,title="Select project folder")
        if folder:
            self.folder = str(Path(folder))
            self._load()
    
    def generateCS(self, ctl:StationEditor, cscsv_mode:int, **kwargs):
        if not self.tg:
            showerr("No traffic generator loaded")
            return
        self.setStatus("Generating stations...")
        if cscsv_mode == 0:
            csv_file = ""
            poly_file = ""
        elif cscsv_mode == 1:
            if ctl.mode == StationEditorMode.GS:
                csv_file = self.state.gscsv if self.state else ""
            else:
                csv_file = self.state.cscsv if self.state else ""
            poly_file = ""
        else:
            csv_file = ""
            poly_file = self.state.poly if self.state else ""
        use_grid = kwargs.pop("use_grid", False)
        assert self.state is not None
        if use_grid:
            if self.state.grid is None:
                showerr("No grid loaded")
                return
            kwargs["grid_file"] = self.state.grid
        kwargs["csv_file"] = csv_file
        kwargs["poly_file"] = poly_file

        def work(ctl, **kwargs):
            try:
                if not self.tg: return
                warns, far_cnt, scc_cnt = self.tg._Station(**kwargs)
                if kwargs["mode"] == "fcs":
                    self._load([LOAD_FCS, LOAD_GEN])
                elif kwargs["mode"] == "scs":
                    self._load([LOAD_SCS, LOAD_GEN])
                elif kwargs["mode"] == "gs":
                    self._load([LOAD_GS, LOAD_GEN])
                return ctl, None, warns, far_cnt, scc_cnt
            except Exception as e:
                print(f"\nError generating CS: {e}")
                traceback.print_exc()
                return ctl, e, [], 0, 0
            
        self._Q.submit("CSGenDone", work, ctl, **kwargs)   
    
    @errwrapper
    def generateVeh(self):
        assert self.tg, _L["MSG_NO_TRAFFIC_GEN"]
        if not self.__checkFolderOpened(): return
        self.setStatus(_L["STA_GEN_VEH"])
        carcnt = try_int(self.entry_carcnt.get(), "Vehicle count")
        carseed = try_int(self.entry_carseed.get(), "Vehicle seed")
        day_count = try_int(self.entry_daycnt.get(), "Vehicle day count")
        
        self.veh_type_editor.save()
        self.tg = TrafficGenerator(self.folder) # Reload traffic generator to ensure vehicle types are up to date

        try:
            pars = self.veh_pars.getAllData()
            new_pars = {
                "v2g_prop":float(self.entry_v2gprop.get()),
                "omega":eval(pars["Omega"]),
                "krel":eval(pars["KRel"]),
                "ksc":eval(pars["KSC"]),
                "kfc":eval(pars["KFC"]),
                "kv2g":eval(pars["KV2G"]),
            }
        except Exception as e:
            raise ValueError("Invalid Vehicle parameters") from e
        
        if self.veh_gen_src.get() == 0:
            mode = TripsGenMode.AUTO
        elif self.veh_gen_src.get() == 1:
            assert self.state is not None
            mode = TripsGenMode.TAZ if self.state.sumo else TripsGenMode.NODE
        else:
            mode = TripsGenMode.POLY
        self.btn_genveh.config(state = DISABLED)

        def work() -> Optional[Exception]:
            try:
                assert self.tg
                self.tg.VTrips(carcnt, carseed, day_count, mode = mode, **new_pars, workers=0 if carcnt >= 10000 else None)
                self._load([])
                return None
            except Exception as e:
                return e
        
        self._Q.submit("VehGenDone", work)

    def draw(self):
        if not self.__checkFolderOpened(): return
        self.cv_net.UnlocateAllEdges()
        s = set(x.strip() for x in self.entry_Ledges.get().split(','))
        self.cv_net.LocateEdges(s)

    def CSCSVDownloadWorker(self):
        if not self.__checkFolderOpened(): return
        self.setStatus("Downloading CS CSV...")
        key = self.CsCsv_editor.entry_amapkey.get()
        def work():
            try:
                StationQuery(self.folder, "", key, True, "cs")
                self._load([LOAD_CSCSV])
                return None
            except Exception as e:
                return e
        
        self._Q.submit("CSCSVDownloadDone", work)
    
    def GSCSVDownloadWorker(self):
        if not self.__checkFolderOpened(): return
        self.setStatus("Downloading GS CSV...")
        key = self.CsCsv_editor.entry_amapkey.get()
        def work():
            try:
                StationQuery(self.folder, "", key, True, "gs")
                self._load([LOAD_CSCSV])
                return None
            except Exception as e:
                return e
        
        self._Q.submit("CSCSVDownloadDone", work)
        
    def setStatus(self, text:str):
        self.sbar.config(text=text)

    def _win(self):
        self.title(_L["TITLE"])

__all__ = ["MainBox"]
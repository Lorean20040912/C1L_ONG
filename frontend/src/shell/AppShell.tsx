import { FixedAssetsHub } from "../screens/mf/FixedAssetsHub";
import { SaveChooser } from "../components/SaveChooser";
import {
  DropLayer,
  MAX_PANES,
  Splitters,
  TabMenu,
  columns,
  useNarrow,
  useSplitView,
} from "./split";
import { DonorHub } from "../screens/donor/DonorHub";
import { InvoiceHub } from "../screens/hub/InvoiceHub";
import { DocHub } from "../screens/hub/DocHub";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { loadUi } from "../lib/uiPrefs";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { api } from "../api/client";
import {
  ROLE_LABELS,
  type OrganizationBrief,
  type Workspace,
} from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { ActivityKindsScreen } from "../screens/admin/ActivityKindsScreen";
import { EconomicActivityScreen } from "../screens/admin/EconomicActivityScreen";
import { StorageScreen } from "../screens/admin/StorageScreen";
import { ArrangeDocsScreen } from "../screens/admin/ArrangeDocsScreen";
import { DonationsScreen } from "../screens/nko/DonationsScreen";
import { ServiceContractsScreen } from "../screens/payroll/ServiceContractsScreen";
import { CpasFillScreen } from "../screens/payroll/CpasFillScreen";
import { FeaturesScreen } from "../screens/admin/FeaturesScreen";
import { ChartScreen } from "../screens/l8/ChartScreen";
import {
  DirectoriesScreen,
  PrintTemplatesScreen,
  ReportVariantsScreen,
  SyncSettingsScreen,
} from "../screens/l8/ConfigScreens";
import { GlobalSearch } from "../screens/l8/GlobalSearch";
import { OpeningBalancesScreen } from "../screens/l8/OpeningBalancesScreen";
import { OrganizationInfoScreen } from "../screens/l8/OrganizationInfoScreen";
import { PersonalSettingsScreen } from "../screens/l8/PersonalSettingsScreen";
import { RightsScreen } from "../screens/l8/RightsScreen";
import { ServiceScreen } from "../screens/l8/ServiceScreen";
import { AssistantScreen } from "../screens/AssistantScreen";
import { AssistantDock } from "../screens/saldo/AssistantDock";
import { handleHotkey, isTyping } from "./hotkeys";
import { ContextMenu } from "./ContextMenu";
import { ItParkScreen } from "../screens/saldo/ItParkScreen";
import { ReviewScreen } from "../screens/saldo/ReviewScreen";
import { SalaryCalculator } from "../screens/payroll/SalaryCalculator";
import { TaxSettlements } from "../screens/payroll/TaxSettlements";
import { TimesheetScreen } from "../screens/payroll/TimesheetScreen";
import { PersonalCardScreen } from "../screens/payroll/PersonalCardScreen";
import { WorkSchedulesScreen } from "../screens/payroll/WorkSchedulesScreen";
import { SimpleJournal } from "../screens/SimpleJournal";
import { GtHousehold } from "../screens/GtHousehold";
import { AccountsScreen } from "../screens/admin/AccountsScreen";
import { BankImportScreen } from "../screens/bank/BankImportScreen";
import { ExchangeRatesScreen } from "../screens/bank/ExchangeRatesScreen";
import { PaymentExportScreen } from "../screens/bank/PaymentExportScreen";
import { BankAccountsScreen } from "../screens/admin/BankAccountsScreen";
import { GrantsScreen } from "../screens/admin/GrantsScreen";
import { AuditScreen } from "../screens/admin/AuditScreen";
import { MembersScreen } from "../screens/admin/MembersScreen";
import { SecurityScreen } from "../screens/admin/SecurityScreen";
import { TasksScreen } from "../screens/admin/TasksScreen";
import { NotificationsScreen } from "../screens/admin/NotificationsScreen";
import { DeadlineCalendarScreen } from "../screens/admin/DeadlineCalendarScreen";
import { PeriodsScreen } from "../screens/admin/PeriodsScreen";
import { PolicyScreen } from "../screens/admin/PolicyScreen";
import { RulesScreen } from "../screens/admin/RulesScreen";
import {
  BudgetLineRatesScreen,
  PayrollBudgetLinesScreen,
  PaymentProjectScreen,
} from "../screens/nko/NkoSetupScreens";
import {
  Closing537Screen,
  CostDistributionScreen,
  FundingAccrualScreen,
  ProjectStatementScreen,
} from "../screens/nko/NkoScreens";
import { GrantAdvancedScreen } from "../screens/grants/GrantAdvancedScreen";
import { StockDistributionScreen } from "../screens/grants/StockDistributionScreen";
import { BudgetExecution } from "../screens/BudgetExecution";
import { ManualOperation } from "../screens/ManualOperation";
import { ManagerDashboard } from "../screens/l7/ManagerDashboard";
import { ObligationsScreen } from "../screens/l7/ObligationsScreen";
import { ReportViewer } from "../screens/l7/ReportViewer";
import { InvoiceForm } from "../screens/InvoiceForm";
import { InvoiceList } from "../screens/InvoiceList";
import {
  Absences,
  Garnishments,
  HrOrders,
  MealTickets,
  VacationReserve,
  PaySheets,
  PdConsents,
  SalaryParams,
  SalaryProjects,
  SalaryReports,
} from "../screens/l5/L5Screens";
import { M1Report, M3Report } from "../screens/l5/StatReports";
import {
  ManualOperations,
  VatAccounting,
  WriteoffItems,
  YearClose,
} from "../screens/l6/L6Screens";
import { MonthCloseScreen } from "../screens/MonthCloseScreen";
import { PaymentForm } from "../screens/PaymentForm";
import { PaymentList } from "../screens/PaymentList";
import { ToPayScreen } from "../screens/bank/ToPayScreen";
import { CostBudgetsScreen } from "../screens/bank/CostBudgetsScreen";
import { ProductionCostScreen } from "../screens/depozit/ProductionCostScreen";
import { SalaryMonthScreen } from "../screens/payroll/SalaryMonthScreen";
import { ReceiptMatchingScreen } from "../screens/sales/ReceiptMatchingScreen";
import { FeedbackListScreen } from "../screens/feedback/FeedbackListScreen";
import { PostingView } from "../screens/PostingView";
import { ContractsScreen } from "../screens/payroll/ContractsScreen";
import { IndividualPayments } from "../screens/payroll/IndividualPayments";
import { Ipc21Screen } from "../screens/payroll/Ipc21Screen";
import { Irm19Screen } from "../screens/payroll/Irm19Screen";
import { LocalTaxObjectsScreen } from "../screens/localtax/LocalTaxObjects";
import { Tl13Screen } from "../screens/localtax/Tl13Screen";
import { PayrollScreen } from "../screens/payroll/PayrollScreen";
import { PersonsScreen } from "../screens/payroll/PersonsScreen";
import { AccountReports } from "../screens/reports/AccountReports";
import { CostItemsScreen } from "../screens/reports/CostItemsScreen";
import { RegulatedReport } from "../screens/reports/RegulatedReport";
import { Rsf2Screen } from "../screens/reports/Rsf2Screen";
import { Tva12Screen } from "../screens/reports/Tva12Screen";
import { Unif25Screen } from "../screens/reports/Unif25Screen";
import { ReportingDataScreen } from "../screens/reports/ReportingDataScreen";
import { EfacturaScreen } from "../screens/import/EfacturaScreen";
import { OnecImportScreen } from "../screens/import/OnecImportScreen";
import { AssetsFromInvoice } from "../screens/fix6/AssetsFromInvoice";
import {
  FundFormation,
  MonthlyAmortization,
} from "../screens/ffx/AssetScreens";
import { ControlFiguresScreen } from "../screens/ffx/ControlFiguresScreen";
import { CurrencySale, Revaluation } from "../screens/ffx/CurrencyScreens";
import { FundersHub } from "../screens/ffx/FundersHub";
import { MfDocuments } from "../screens/mf/MfScreens";
import { MfInventory, MfInventoryDoc } from "../screens/mf/MfInventory";
import { MfDocTab } from "../screens/mf/MfDocTab";
import { Writeoff } from "../screens/fix6/Writeoff";
import { GrantDepreciation } from "../screens/fix6/GrantDepreciation";
import { GrantPurchases } from "../screens/fix6/GrantPurchases";
import { FundingHub } from "../screens/fix6/FundingHub";
import { DonorPackage } from "../screens/fix6/DonorPackage";
import { CalcTypes } from "../screens/fix6/CalcTypes";
import { L2Docs } from "../screens/l2/L2Docs";
import { Settlements } from "../screens/l2/Settlements";
import { CounterpartyCard } from "../screens/l2/CounterpartyCard";
import { EfacturaOutbox } from "../screens/l2/EfacturaOutbox";
import { PeriodAdjustments } from "../screens/fix6/PeriodAdjustments";
import { CounterpartiesScreen } from "../screens/fix6/CounterpartiesScreen";
import { DepartmentsScreen } from "../screens/fix6/DepartmentsScreen";
import { DocumentSources } from "../screens/fix6/DocumentSources";
import { BankProfiles } from "../screens/fix6/BankProfiles";
import { ScannedDocuments } from "../screens/fix6/ScannedDocuments";
import { VatScreen } from "../screens/fix8/VatScreen";
import { GeneralLedger } from "../screens/fix8/GeneralLedger";
import { CheckHub } from "../screens/fix8/CheckHub";
import { DepozitAssets } from "../screens/depozit/DepozitAssets";
import { DepozitDocsScreen } from "../screens/depozit/DepozitDocsScreen";
import { DepozitNomenclator } from "../screens/depozit/DepozitNomenclator";
import { StockDocsScreen } from "../screens/stocks/StockDocsScreen";
import { VerificationSettingsScreen } from "../screens/verifications/VerificationSettingsScreen";
import {
  AdvancesScreen,
  BankStatementScreen,
  CashBookScreen,
  CashFlowItemsScreen,
  CashFlowReportScreen,
  CurrenciesScreen,
  FiscalRegistersScreen,
  MoneyDocsScreen,
} from "../screens/cashfin/CashFinScreens";
import { TreasuryList } from "../screens/treasury/TreasuryList";
import { TreasuryForm } from "../screens/treasury/TreasuryForm";
import { SupplierDebts } from "../screens/treasury/SupplierDebts";
import { DebtDynamics } from "../screens/treasury/DebtDynamics";
import { ReceivedInvoices } from "../screens/treasury/ReceivedInvoices";
import type { TreasuryKind } from "../api/treasury";
import { SalesInvoiceList } from "../screens/sales/SalesInvoiceList";
import { SalesInvoiceForm } from "../screens/sales/SalesInvoiceForm";
import { CustomerBalances } from "../screens/sales/CustomerBalances";
import { HomeScreen } from "./HomeScreen";
import { PlaceholderScreen } from "./PlaceholderScreen";
import { ProfileContext, useProfileLoader } from "./profile";
import { SECTIONS } from "./sections";
import { SectionPanel } from "./SectionPanel";
import { ReportsScreen } from "../screens/reports/ReportsScreen";
import {
  SCREEN_LINKS,
  ShellContext,
  tabForLink,
  type ShellApi,
  type Tab,
} from "./tabs";

const HOME: Tab = {
  id: "home",
  title: "Pagina inițială",
  kind: "home",
  fixed: true,
};

export function AppShell() {
  const { orgId = "" } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const { user, logout } = useAuth();
  const [orgs, setOrgs] = useState<OrganizationBrief[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [tabs, setTabs] = useState<Tab[]>([HOME]);
  // meniul din stânga restrâns la pictograme: mai mult loc pentru tabelele mari (ținut minte în browser)
  const [mini, setMini] = useState(
    () => localStorage.getItem("contahub.nav.mini") === "1",
  );
  const toggleMini = useCallback(
    () =>
      setMini((m) => {
        localStorage.setItem("contahub.nav.mini", m ? "0" : "1");
        return !m;
      }),
    [],
  );
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "\\") {
        e.preventDefault();
        toggleMini();
      }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [toggleMini]);
  const split = useSplitView(HOME.id);
  const { view, setActive } = split;
  const active = view.active;
  const narrow = useNarrow();
  const mainRef = useRef<HTMLElement>(null);
  const [fr, setFr] = useState<number[] | null>(null); // în timpul tragerii despărțitorului
  const [dragTab, setDragTab] = useState<string | null>(null);
  const [pickOpen, setPickOpen] = useState(false);
  useEffect(() => {
    if (!pickOpen) return;
    const close = (e: MouseEvent) => {
      if (!(e.target as HTMLElement).closest(".split-pick")) setPickOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [pickOpen]);
  const [menu, setMenu] = useState<{ id: string; x: number; y: number } | null>(
    null,
  );

  useEffect(() => {
    api<Workspace[]>("/workspaces")
      .then((ws) => setOrgs(ws.flatMap((w) => w.organizations)))
      .catch((e: Error) => setError(e.message));
  }, []);

  // altă organizație = alt set de file (documentele deschise erau ale celeilalte)
  useEffect(() => {
    // „Importă din 1C” din Bazele mele deschide direct ecranul respectiv
    const title = (location.state as { open?: string } | null)?.open;
    if (title && SCREEN_LINKS[title]) {
      const tab = tabForLink(title);
      setTabs([HOME, { ...tab, key: tab.id }]);
      split.reset(tab.id);
      return;
    }
    setTabs([HOME]);
    split.reset(HOME.id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orgId]);

  // aspectul interfeței ales de utilizator (Setări personale sau asistentul)
  useEffect(() => {
    loadUi(orgId);
  }, [orgId]);

  const profile = useProfileLoader(orgId);
  const org = useMemo(() => orgs.find((o) => o.id === orgId), [orgs, orgId]);

  const openTab = useCallback((tab: Tab, opts?: { side?: boolean }) => {
    setTabs((t) =>
      t.some((x) => x.id === tab.id)
        ? // fila deschisă primește parametrii noi (ex. filtrul ales pe pagina inițială)
          t.map((x) =>
            x.id === tab.id && tab.params ? { ...x, params: tab.params } : x,
          )
        : [...t, { ...tab, key: tab.key ?? tab.id }],
    );
    if (opts?.side) split.openSide(tab.id);
    else setActive(tab.id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // filele curente pentru închidere: un formular poate închide fila imediat după ce
  // i s-a schimbat id-ul (document nou salvat), înainte de următoarea randare
  const tabsRef = useRef(tabs);
  tabsRef.current = tabs;
  const activeRef = useRef(active);
  activeRef.current = active;

  const closeTab = useCallback((id: string, options?: { force?: boolean }) => {
    const current = tabsRef.current;
    const i = current.findIndex((x) => x.id === id);
    if (i < 0 || current[i].fixed) return;
    if (
      !options?.force &&
      current[i].dirty &&
      !window.confirm(
        `„${current[i].title}” are modificări nesalvate. Închideți fără salvare?`,
      )
    )
      return;
    const next = current.filter((x) => x.id !== id);
    tabsRef.current = next;
    setTabs(next);
    split.dropTab(id, next[Math.max(0, i - 1)].id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const updateTab = useCallback((id: string, patch: Partial<Tab>) => {
    const t = tabsRef.current;
    const i = t.findIndex((x) => x.id === id);
    if (i < 0) return;
    const next = [...t.slice(0, i), { ...t[i], ...patch }, ...t.slice(i + 1)];
    tabsRef.current = next;
    setTabs(next);
    // un document nou salvat primește id-ul lui real; fila activă îl urmează
    if (patch.id && patch.id !== id) split.renameTab(id, patch.id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // tastele ca în 1C (docs/08 §3). Ctrl+Tab e luat de browser: și Alt+PageDown / Alt+PageUp schimbă fila.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented) return;
      const i = tabs.findIndex((t) => t.id === active);
      if (
        (e.ctrlKey && e.key === "Tab") ||
        (e.altKey && (e.key === "PageDown" || e.key === "PageUp"))
      ) {
        e.preventDefault();
        const step = e.shiftKey || e.key === "PageUp" ? tabs.length - 1 : 1;
        setActive(tabs[(i + step) % tabs.length].id);
        return;
      }
      if (e.key === "Escape") {
        // în câmp: doar iese din câmp (nu se pierde formularul); altfel închide fila
        if (isTyping(document.activeElement))
          (document.activeElement as HTMLElement).blur();
        else closeTab(active);
        return;
      }
      handleHotkey(
        e,
        document.querySelector<HTMLElement>(
          `[data-tab="${CSS.escape(active)}"]`,
        ),
      );
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [active, tabs, closeTab]);

  // utilizatori activi (service): bătaie de inimă la fiecare minut, cu ecranul curent; sesiunea încheiată de administrator ieșe din cont
  useEffect(() => {
    let key = "";
    try {
      key = sessionStorage.getItem("contahub.session") ?? "";
      if (!key) {
        key = (
          crypto.randomUUID?.() ?? String(Date.now()) + Math.random()
        ).replace(/-/g, "");
        sessionStorage.setItem("contahub.session", key);
      }
    } catch {
      key = String(Date.now()) + "00000000";
    }
    const beat = () =>
      api<{ terminated: boolean }>(
        `/organizations/${orgId}/service/heartbeat`,
        {
          method: "POST",
          body: {
            session_key: key.padEnd(8, "0").slice(0, 64),
            screen:
              tabsRef.current.find((t) => t.id === activeRef.current)?.title ??
              null,
          },
        },
      )
        .then((r) => r.terminated && logout())
        .catch(() => undefined);
    beat();
    const t = setInterval(beat, 60000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orgId]);

  const vis = narrow
    ? [active]
    : view.panes.filter((p) => tabs.some((t) => t.id === p));
  const splitOn = vis.length > 1;
  const widths =
    fr && fr.length === vis.length
      ? fr
      : split.fr.length === vis.length
        ? split.fr
        : vis.map(() => 1);

  const shell: ShellApi = useMemo(
    () => ({ orgId, role: org?.role, openTab, closeTab, updateTab }),
    [orgId, org?.role, openTab, closeTab, updateTab],
  );

  return (
    <ShellContext.Provider value={shell}>
      <ProfileContext.Provider value={profile}>
        <div className={`shell${mini ? " nav-mini" : ""}`}>
          <header className="shell-top">
            <button
              className="link"
              onClick={() => navigate("/")}
              title="Bazele mele"
              aria-label="Bazele mele"
            >
              ☰
            </button>
            <span className="logo">
              Conta<b>Hub</b>
            </span>
            <select
              value={orgId}
              onChange={(e) => navigate(`/org/${e.target.value}`)}
              aria-label="Organizația curentă"
            >
              {!org && <option value={orgId}>…</option>}
              {orgs
                .filter((o) => !o.hidden || o.id === orgId)
                .map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.name}
                  </option>
                ))}
            </select>
            <GlobalSearch />
            <span className="user" title={user?.email}>
              {user?.full_name}
              {org ? ` · ${ROLE_LABELS[org.role]}` : ""}
            </span>
            <button className="b" onClick={logout}>
              Ieșire
            </button>
          </header>

          <nav className="sections" aria-label="Secțiuni">
            <button
              className="nav-toggle"
              onClick={toggleMini}
              title={
                mini
                  ? "Arată meniul (Ctrl+\\)"
                  : "Ascunde meniul, ca să încapă mai mult pe ecran (Ctrl+\\)"
              }
              aria-label={mini ? "Arată meniul" : "Ascunde meniul"}
            >
              <span className="ico">{mini ? "»" : "«"}</span>
              <span className="t">Ascunde meniul</span>
            </button>
            {SECTIONS.filter((s) => profile.sectionVisible(s.id)).map((s) => {
              // „Pentru conducător” deschide direct panoul, fără listă de legături
              const boss =
                s.id === "head" ? tabForLink("Panou conducător") : null;
              const id =
                s.id === "home" ? HOME.id : boss ? boss.id : `section:${s.id}`;
              return (
                <button
                  key={s.id}
                  title={mini ? s.title : undefined}
                  className={active === id ? "active" : ""}
                  onClick={() =>
                    s.id === "home"
                      ? setActive(HOME.id)
                      : boss
                        ? openTab({ ...boss, title: s.title })
                        : openTab({
                            id,
                            title: s.title,
                            kind: "section",
                            params: { section: s.id },
                          })
                  }
                >
                  <span className="ico">{s.icon}</span>
                  <span className="t">{s.title}</span>
                </button>
              );
            })}
          </nav>

          <div className="tabbar">
            <div className="tabs" role="tablist">
              {tabs.map((t) => (
                <div
                  key={t.key ?? t.id}
                  role="tab"
                  tabIndex={0}
                  aria-selected={t.id === active}
                  className={`tab${t.id === active ? " active" : ""}${splitOn && vis.includes(t.id) ? " shown" : ""}`}
                  title={
                    splitOn && vis.includes(t.id)
                      ? `${t.title} — pe ecran (panoul ${vis.indexOf(t.id) + 1})`
                      : "Clic dreapta sau trageți fila pe ecran: deschide alături"
                  }
                  draggable
                  onDragStart={(e) => {
                    e.dataTransfer.setData("text/plain", t.title);
                    e.dataTransfer.effectAllowed = "move";
                    setDragTab(t.id);
                  }}
                  onDragEnd={() => setDragTab(null)}
                  onClick={() => setActive(t.id)}
                  onAuxClick={(e) => {
                    if (e.button === 1 && !t.fixed) closeTab(t.id);
                  }}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    setMenu({ id: t.id, x: e.clientX, y: e.clientY });
                  }}
                  onKeyDown={(e) => e.key === "Enter" && setActive(t.id)}
                >
                  {splitOn && vis.includes(t.id) && (
                    <span className="pane-no">{vis.indexOf(t.id) + 1}</span>
                  )}
                  {t.title}
                  {t.dirty ? " *" : ""}
                  {!narrow && !vis.includes(t.id) && vis.length < MAX_PANES && (
                    <button
                      className="x side"
                      aria-label={`Deschide ${t.title} alături`}
                      title="Deschide alături (ecran dublu)"
                      onClick={(e) => {
                        e.stopPropagation();
                        split.openSide(t.id);
                      }}
                    >
                      ⧉
                    </button>
                  )}
                  {!t.fixed && (
                    <button
                      className="x"
                      aria-label={`Închide ${t.title}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        closeTab(t.id);
                      }}
                    >
                      ×
                    </button>
                  )}
                </div>
              ))}
            </div>
            {!narrow && (
              <div className="split-tools">
                {splitOn && (
                  <button
                    className="b"
                    title="Înapoi la o singură filă pe ecran"
                    onClick={() => split.single()}
                  >
                    ▭ Un ecran
                  </button>
                )}
                {vis.length < MAX_PANES && (
                  <span className="split-pick">
                    <button
                      className={`b${pickOpen ? " on" : ""}`}
                      aria-haspopup="menu"
                      aria-expanded={pickOpen}
                      title="Pune încă o filă alături, pe același ecran"
                      onClick={() => setPickOpen((v) => !v)}
                    >
                      ⧉ {splitOn ? "Încă o filă alături" : "Ecran dublu"} ▾
                    </button>
                    {pickOpen && (
                      <div className="split-menu" role="menu">
                        <div className="muted small">
                          Alegeți fila care se deschide alături:
                        </div>
                        {tabs.filter((t) => !vis.includes(t.id)).length ===
                          0 && (
                          <div className="muted small">
                            Deschideți întâi încă o filă din meniu.
                          </div>
                        )}
                        {tabs
                          .filter((t) => !vis.includes(t.id))
                          .map((t) => (
                            <button
                              key={t.key ?? t.id}
                              role="menuitem"
                              onClick={() => {
                                split.openSide(t.id);
                                setPickOpen(false);
                              }}
                            >
                              ⧉ {t.title}
                            </button>
                          ))}
                        <div className="muted small split-help">
                          Sau: ⧉ pe orice filă, clic dreapta pe filă sau trageți
                          fila pe ecran. Lățimile se schimbă trăgând bara dintre
                          panouri.
                        </div>
                      </div>
                    )}
                  </span>
                )}
              </div>
            )}
          </div>

          <main
            ref={mainRef}
            className={`main${splitOn ? " split" : ""}${dragTab ? " dragging" : ""}`}
            style={
              splitOn ? { gridTemplateColumns: columns(widths) } : undefined
            }
          >
            {error && <div className="error">{error}</div>}
            {/* filele rămân montate (ascunse), ca un formular început să nu se piardă la comutare sau la împărțirea ecranului */}
            {tabs.map((t) => {
              const at = vis.indexOf(t.id);
              return (
                <div
                  key={t.key ?? t.id}
                  hidden={at < 0}
                  data-tab={t.id}
                  className={`pane${splitOn && t.id === active ? " focused" : ""}`}
                  style={
                    splitOn && at >= 0
                      ? { gridColumn: 2 * at + 1, gridRow: 1 }
                      : undefined
                  }
                  onMouseDownCapture={
                    splitOn && t.id !== active
                      ? () => setActive(t.id)
                      : undefined
                  }
                >
                  {splitOn && (
                    <div className="pane-head">
                      <span className="pane-no">{at + 1}</span>
                      <b title={t.title}>{t.title}</b>
                      <button
                        className="b link"
                        title="Doar această filă pe ecran"
                        onClick={() => {
                          setActive(t.id);
                          split.single();
                        }}
                      >
                        ⤢
                      </button>
                      <button
                        className="b link"
                        title="Scoate din ecranul împărțit (fila rămâne deschisă sus)"
                        onClick={() => split.closePane(t.id)}
                      >
                        ✕
                      </button>
                    </div>
                  )}
                  <div className="pane-body">
                    <Screen tab={t} org={org} />
                  </div>
                </div>
              );
            })}
            {splitOn && (
              <Splitters
                fr={widths}
                container={mainRef}
                onChange={(x, done) => {
                  if (done) {
                    split.saveFr(x);
                    setFr(null);
                  } else setFr(x);
                }}
              />
            )}
            {dragTab && !narrow && (
              <DropLayer
                count={vis.length}
                fr={splitOn ? widths : [1]}
                onReplace={(i) => {
                  split.placeAt(dragTab, i);
                  setDragTab(null);
                }}
                onSide={(i) => {
                  split.openSide(dragTab, i);
                  setDragTab(null);
                }}
              />
            )}
          </main>
          {menu && (
            <TabMenu
              at={menu}
              onClose={() => setMenu(null)}
              items={[
                {
                  label: "⧉ Deschide alături",
                  run: () => split.openSide(menu.id),
                  disabled: narrow || (vis.includes(menu.id) && splitOn),
                },
                {
                  label: "⤢ Doar ea pe ecran",
                  run: () => {
                    setActive(menu.id);
                    split.single();
                  },
                  disabled: !splitOn,
                },
                {
                  label: "▭ Scoate din ecranul împărțit",
                  run: () => split.closePane(menu.id),
                  disabled: !(splitOn && vis.includes(menu.id)),
                },
                {
                  label: "× Închide fila",
                  run: () => closeTab(menu.id),
                  disabled: !!tabs.find((x) => x.id === menu.id)?.fixed,
                },
              ]}
            />
          )}
          <AssistantDock />
          <SaveChooser orgId={orgId} />
          <ContextMenu active={active} />
        </div>
      </ProfileContext.Provider>
    </ShellContext.Provider>
  );
}

function Screen({
  tab,
  org,
}: {
  tab: Tab;
  org: OrganizationBrief | undefined;
}) {
  const p = tab.params ?? {};
  switch (tab.kind) {
    case "home":
      return <HomeScreen org={org} />;
    case "section": {
      const section = SECTIONS.find((s) => s.id === p.section);
      return section ? <SectionPanel section={section} /> : null;
    }
    case "invoice-list":
      return <InvoiceList />;
    case "purchase-hub":
      return <InvoiceHub side="purchase" initialState={p.state} />;
    case "money-hub":
    case "money-register": // registrul documentelor bănești = lista bănească (intrare / ieșire, articol, filtre)
      return <DocHub area="money" />;
    case "all-docs-hub":
      return <DocHub area="all" />;
    case "stock-hub":
      return <DocHub area="stock" />;
    case "sales-hub":
      return <InvoiceHub side="sales" initialState={p.state} />;
    case "invoice":
      return (
        <InvoiceForm
          tabId={tab.id}
          documentId={p.documentId}
          copyFrom={p.copyFrom}
        />
      );
    case "payment-list":
      return <PaymentList />;
    case "payment":
      return (
        <PaymentForm
          tabId={tab.id}
          documentId={p.documentId}
          invoiceId={p.invoiceId}
          direction={p.direction}
          copyFrom={p.copyFrom}
          prefill={p.prefill}
        />
      );
    case "budget":
      return <BudgetExecution />;
    case "month-close":
      return <MonthCloseScreen />;
    case "grants":
      return <GrantsScreen />;
    case "policy":
      return <PolicyScreen />;
    case "rules":
      return <RulesScreen />;
    case "bank-accounts":
      return <BankAccountsScreen />;
    case "bank-import":
      return <BankImportScreen />;
    case "payment-export":
      return <PaymentExportScreen />;
    case "to-pay":
      return <ToPayScreen />;
    case "cost-budgets":
      return <CostBudgetsScreen />;
    case "production-cost":
      return <ProductionCostScreen />;
    case "salary-month":
      return <SalaryMonthScreen />;
    case "receipt-matching":
      return <ReceiptMatchingScreen />;
    case "feedback":
      return <FeedbackListScreen />;
    case "exchange-rates":
      return <ExchangeRatesScreen />;
    case "members":
      return <MembersScreen />;
    case "security":
      return <SecurityScreen />;
    case "audit":
      return <AuditScreen />;
    case "tasks":
      return <TasksScreen />;
    case "notifications":
      return <NotificationsScreen />;
    case "deadline-calendar":
      return <DeadlineCalendarScreen />;
    case "periods":
      return <PeriodsScreen />;
    case "accounts":
      return <AccountsScreen />;
    case "trial-balance":
      return (
        <ReportViewer
          key={tab.id}
          code="osv"
          preset={p.preset ? JSON.parse(p.preset) : undefined}
        />
      );
    case "rpt":
      return (
        <ReportViewer
          key={tab.id}
          code={p.code}
          preset={p.preset ? JSON.parse(p.preset) : undefined}
        />
      );
    case "obligations":
      return <ObligationsScreen />;
    case "dashboard":
      return <ManagerDashboard />;
    case "manual":
      return <ManualOperation tabId={tab.id} />;
    case "onec-import":
      return <OnecImportScreen />;
    case "efactura":
      return <EfacturaScreen />;
    case "persons":
      return <PersonsScreen />;
    case "contracts":
      return <ContractsScreen />;
    case "payroll":
      return <PayrollScreen initialPeriod={p.period} org={org} />;
    case "individual-payments":
      return <IndividualPayments />;
    case "local-tax-objects":
      return <LocalTaxObjectsScreen />;
    case "tl13":
      return <Tl13Screen />;
    case "irm19":
      return <Irm19Screen />;
    case "ipc21":
      return <Ipc21Screen />;
    case "ong17":
      return <RegulatedReport code="ONG17" periodFrom={p.periodFrom} />;
    case "rsf2":
      return <Rsf2Screen section={p.section} />;
    case "tva12":
      return <Tva12Screen period={p.period} />;
    case "unif25":
      return <Unif25Screen />;
    case "reports-hub":
      return <ReportsScreen />;
    case "con5":
      return <RegulatedReport code="5-CON" periodFrom={p.periodFrom} />;
    case "account-card":
      return <AccountReports mode="card" accountId={p.accountId} preset={p} />;
    case "account-analysis":
      return (
        <AccountReports mode="analysis" accountId={p.accountId} preset={p} />
      );
    case "cost-items":
      return <CostItemsScreen />;
    case "features":
      return <FeaturesScreen />;
    case "org-info":
      return <OrganizationInfoScreen initialTab={p.section} />;
    case "chart":
      return <ChartScreen />;
    case "opening-balances":
      return <OpeningBalancesScreen />;
    case "personal-settings":
      return <PersonalSettingsScreen />;
    case "service":
      return <ServiceScreen initialTab={p.tab} />;
    case "rights":
      return <RightsScreen />;
    case "directories":
      return <DirectoriesScreen />;
    case "print-templates":
      return <PrintTemplatesScreen />;
    case "report-variants":
      return <ReportVariantsScreen />;
    case "sync-settings":
      return <SyncSettingsScreen />;
    case "activity-kinds":
      return <ActivityKindsScreen />;
    case "economic-activity":
      return <EconomicActivityScreen />;
    case "storage":
      return <StorageScreen />;
    case "assistant":
      return (
        <AssistantScreen
          key={p.conversation ?? "new"}
          conversation={p.conversation}
        />
      );
    case "tax-settlements":
      return <TaxSettlements />;
    case "timesheet":
      return <TimesheetScreen org={org} initialPeriod={p.period} />;
    case "personal-card":
      return <PersonalCardScreen />;
    case "work-schedules":
      return <WorkSchedulesScreen org={org} />;
    case "salary-calculator":
      return <SalaryCalculator />;
    case "review":
      return <ReviewScreen />;
    case "it-park":
      return <ItParkScreen />;
    case "simple-journal":
      return <SimpleJournal />;
    case "gt-household":
      return <GtHousehold />;
    case "reporting-data":
      return <ReportingDataScreen />;
    case "donors":
      return <FundersHub initial="donors" />;
    case "grant-advanced":
      return <GrantAdvancedScreen />;
    case "nko-statement":
      return <ProjectStatementScreen />;
    case "nko-distribution":
      return <CostDistributionScreen />;
    case "nko-closing":
      return <Closing537Screen />;
    case "nko-rates":
      return <BudgetLineRatesScreen />;
    case "nko-payroll-lines":
      return <PayrollBudgetLinesScreen />;
    case "nko-payments":
      return <PaymentProjectScreen />;
    case "nko-accrual":
      return <FundingAccrualScreen />;
    case "donations":
      return <DonationsScreen />;
    case "service-contracts":
      return <ServiceContractsScreen />;
    case "cpas-fill":
      return <CpasFillScreen />;
    case "arrange-docs":
      return <ArrangeDocsScreen />;
    case "stock-distribution":
      return <StockDistributionScreen />;
    case "asset-invoice":
      return <AssetsFromInvoice />;
    case "funders":
      return <FundersHub />;
    case "funding-receipt":
      return <FundingHub initial="receipt" />;
    case "currency-sale":
      return <CurrencySale />;
    case "revaluation":
      return <Revaluation />;
    case "mf-register":
    case "fixed-assets":
    case "commissioning":
    case "commissioning-act":
      // punerea în funcțiune se face doar prin actul din fișa MF (document MF cu formarea fondului)
      return <FixedAssetsHub />;
    case "mf-docs":
      return <MfDocuments initialForm={p.form} initialAsset={p.asset} />;
    case "mf-inventory":
      return <MfInventory />;
    case "mf-doc":
      return <MfDocTab id={p.id} />;
    case "mf-inventory-doc":
      return <MfInventoryDoc id={p.id} />;
    case "fund-formation":
      return <FundFormation />;
    case "monthly-amortization":
      return <MonthlyAmortization />;
    case "control-figures":
      return <ControlFiguresScreen />;
    case "writeoff":
      return <Writeoff initialAsset={p.assetId} />;
    case "grant-depreciation":
      return <GrantDepreciation />;
    case "grant-purchases":
      return <GrantPurchases />;
    case "funding":
      return <FundingHub />;
    case "donor-package":
      return <DonorPackage />;
    case "donor-hub":
      return <DonorHub startTab={p.tab} />;
    case "calc-types":
      return <CalcTypes />;
    case "l5-params":
      return <SalaryParams />;
    case "l5-hr":
      return <HrOrders />;
    case "l5-absences":
      return <Absences />;
    case "l5-garnish":
      return <Garnishments />;
    case "l5-meal":
      return <MealTickets />;
    case "l5-reserve":
      return <VacationReserve />;
    case "l5-projects":
      return <SalaryProjects />;
    case "l5-sheets-cash":
      return <PaySheets kind="cash" />;
    case "l5-sheets-bank":
      return <PaySheets kind="bank" />;
    case "l5-rep-statement":
      return <SalaryReports report="statement" />;
    case "l5-rep-contrib":
      return <SalaryReports report="contributions" />;
    case "l5-rep-cost":
      return <SalaryReports report="cost-by-project" />;
    case "l5-rep-unpaid":
      return <SalaryReports report="unpaid" />;
    case "l5-rep-leave":
      return <SalaryReports report="leave-balance" />;
    case "l5-rep-hired":
      return <SalaryReports report="hired-dismissed" />;
    case "l5-rep-sick":
      return <SalaryReports report="sick-register" />;
    case "l5-rep-accruals":
      return <SalaryReports report="accruals" />;
    case "l5-rep-laborcost":
      return <SalaryReports report="labor-cost" />;
    case "l5-rep-exempt":
      return <SalaryReports report="exemptions" />;
    case "l5-pd":
      return <PdConsents />;
    case "l5-m1":
      return <M1Report />;
    case "l5-m3":
      return <M3Report />;
    case "l6-operations":
      return <ManualOperations />;
    case "l6-vat":
      return <VatAccounting />;
    case "l6-writeoff":
      return <WriteoffItems />;
    case "l6-year":
      return <YearClose />;
    case "period-adjustments":
      return <PeriodAdjustments />;
    case "l2-docs":
      return <L2Docs key={p.kind} kind={p.kind} />;
    case "l2-settlements":
      return <Settlements />;
    case "l2-counterparty":
      return <CounterpartyCard />;
    case "l2-efactura":
      return <EfacturaOutbox />;
    case "counterparties":
      return <CounterpartiesScreen />;
    case "departments":
      return <DepartmentsScreen />;
    case "doc-sources":
      return <DocumentSources />;
    case "bank-profiles":
      return <BankProfiles />;
    case "scans":
      return <ScannedDocuments />;
    case "vat":
      return <VatScreen />;
    case "general-ledger":
      return <GeneralLedger />;
    case "accounting-check":
      return <CheckHub />;
    case "stock-docs":
      return <StockDocsScreen highlight={p.documentId} />;
    case "depozit-docs":
      return <DepozitDocsScreen group="depozit" highlight={p.documentId} />;
    case "depozit-omvsd":
      return <DepozitDocsScreen group="omvsd" highlight={p.documentId} />;
    case "depozit-productie":
      return <DepozitDocsScreen group="productie" highlight={p.documentId} />;
    case "depozit-nomenclator":
      return <DepozitNomenclator />;
    case "depozit-assets":
      return <DepozitAssets />;
    case "verifications":
      return <CheckHub initial="rules" />;
    case "verification-settings":
      return <VerificationSettingsScreen />;
    case "bank-receipts":
      return <PaymentList direction="incoming" />;
    case "bank-payments":
      return <PaymentList direction="outgoing" />;
    case "cash-receipts":
      return <TreasuryList kind="cash_receipt" />;
    case "cash-payments":
      return <TreasuryList kind="cash_payment" />;
    case "advance-reports":
      return <TreasuryList kind="advance_report" />;
    case "bank-transfers":
      return <TreasuryList kind="bank_transfer" />;
    case "currencies":
      return <CurrenciesScreen />;
    case "cash-flow-items":
      return <CashFlowItemsScreen />;
    case "cash-book":
      return <CashBookScreen />;
    case "bank-statement":
      return <BankStatementScreen />;
    case "advances-outstanding":
      return <AdvancesScreen />;
    case "money-docs":
      return <MoneyDocsScreen />;
    case "fiscal-registers":
      return <FiscalRegistersScreen />;
    case "cash-flow-report":
      return <CashFlowReportScreen />;
    case "service-acts":
      return <TreasuryList kind="service_act" />;
    case "treasury-doc":
      return (
        <TreasuryForm
          tabId={tab.id}
          kind={p.kind as TreasuryKind}
          documentId={p.documentId}
          prefill={p.prefill}
        />
      );
    case "sales-invoices":
      return <SalesInvoiceList />;
    case "sales-invoice":
      return (
        <SalesInvoiceForm
          tabId={tab.id}
          documentId={p.documentId}
          copyFrom={p.copyFrom}
        />
      );
    case "customer-balances":
      return <CustomerBalances />;
    case "received-invoices":
      return <ReceivedInvoices />;
    case "debt-dyn-customers":
      return <DebtDynamics kind="customers" />;
    case "debt-dyn-suppliers":
      return <DebtDynamics kind="suppliers" />;
    case "supplier-debts":
      return <SupplierDebts />;
    case "dtkt":
      return (
        <PostingView
          route={p.route}
          documentId={p.documentId}
          title={tab.title}
        />
      );
    default:
      return <PlaceholderScreen title={tab.title} />;
  }
}

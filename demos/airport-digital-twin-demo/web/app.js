const scenarioMeta = {
  normal: { title: "正常營運", layer: "normal.usda", tag: "BASELINE" },
  congestion: { title: "壅塞測試", layer: "congestion.usda", tag: "CAPACITY STRESS" },
  gate_closure: { title: "A2登機門關閉", layer: "gate_closure.usda", tag: "RECOVERY PLAN" }
};

const state = {
  scenario: "normal", data: null, baseData: null, time: 0, playing: false, labels: true,
  panX: 0, panY: 0, zoom: 1, drag: null, animation: null,
  airports: [], activeAirport: "TPE", compareLeft: "TPE", compareRight: "HND", syncLoad: 150, omniAutoSync: true, omniLastKey: "", feedbackRevision: 0, feedbackApplying: false, permissions: null, role: "viewer", identity: null, csrfToken: null, aclAudit: null, aclHistory: [], aclDetailReport: null, aclDetailHistorical: false, aclFilter: "errors", baseline: null, alerts: [], alertUnreadSeen: 0, changeRequests: [], promotions: [], connectionJobs: [], agentDemoAvailable: false, agentFleet: null, fleetDemoAvailable: false, fleetAlertSeen: 0, workloadIdentities: [], workloadIdentitySummary: null, workloadGatewayConfigured: false, workloadLegacyAllowed: false, environmentProfiles: [], environmentComparison: null, environmentRules: [], maintenanceWindows: [], maintenanceEvidence: null,
  whatIf: { passengerPercent: 100, counters: 4, flight: "FO101", gate: "A1" }
};

const canvas = document.querySelector("#airport-canvas");
const ctx = canvas.getContext("2d");
const slider = document.querySelector("#time-slider");

function $ (selector) { return document.querySelector(selector); }
function clamp(value, min, max) { return Math.max(min, Math.min(max, value)); }
function pad(value) { return String(value).padStart(2, "0"); }
function formatTime(minutes) { return `${pad(Math.floor(minutes / 60))}:${pad(minutes % 60)}`; }
function toast(message) {
  const node = $("#toast"); node.textContent = message; node.classList.add("show");
  clearTimeout(toast.timer); toast.timer = setTimeout(() => node.classList.remove("show"), 1900);
}

function airportById(id) { return state.airports.find(airport => airport.id === id); }
function formatKpi(value, key) { return ["daily_passengers", "daily_flights"].includes(key) ? value.toLocaleString("zh-TW") : value; }
async function loadAirports() {
  const response = await fetch("/config/airports.json", {cache:"no-store"});
  if (!response.ok) throw new Error(`機場資料 HTTP ${response.status}`);
  state.airports = (await response.json()).airports;
  const options = state.airports.map(airport => `<option value="${airport.id}">${airport.id} · ${airport.name_zh}</option>`).join("");
  $("#compare-left").innerHTML = options; $("#compare-right").innerHTML = options;
  $("#compare-left").value = state.compareLeft; $("#compare-right").value = state.compareRight; renderAirportPortfolio(); renderDynamicSimulation();
}
async function loadPermissions() {
  const response=await fetch("/api/permissions",{cache:"no-store"}); if(!response.ok)throw new Error(`權限資料 HTTP ${response.status}`);
  state.permissions=await response.json();const identity=state.permissions.identity||{};state.identity=identity.user||null;state.csrfToken=identity.csrfToken||null;state.role=state.identity?.role||state.permissions.defaultRole;renderIdentity();renderPermissions();
}
function renderIdentity(){const signed=Boolean(state.identity);$("#identity-name").textContent=signed?state.identity.displayName:"尚未登入";$("#identity-provider").textContent=signed?`${state.identity.provider} · ${state.identity.groups.join(", ")}`:"ENTERPRISE IDENTITY";$("#login-button").hidden=signed;$("#logout-button").hidden=!signed;$("#enterprise-identity").textContent=signed?`${state.identity.username} · ${state.identity.role}`:"SIGNED OUT";}
function currentRole(){return state.permissions&&state.permissions.roles[state.role];}
function renderPermissions(){
  const role=currentRole(); if(!role)return;
  $("#role-name").textContent=role.label; $("#role-layer").textContent=role.layer||"COMPOSED STAGE · READ ONLY"; $("#role-capabilities").textContent=role.description;
  const canSync=PermissionCore.canSync(role); $("#sync-omniverse").disabled=!canSync; $("#auto-sync").disabled=!canSync; if(!canSync)state.omniAutoSync=false;
  $("#passenger-volume").disabled=!PermissionCore.can(role,"simulation.loadPercent"); $("#counter-count").disabled=!PermissionCore.can(role,"simulation.loadPercent");
  $("#flight-select").disabled=!PermissionCore.can(role,"aircraft.assignedGate"); $("#gate-select").disabled=!PermissionCore.can(role,"aircraft.assignedGate");
  updateGovernanceAccess();
}
async function pollAclAudit(){
  try {
    const response=await fetch("/api/nucleus/audit",{cache:"no-store"}); if(!response.ok)throw new Error(`HTTP ${response.status}`); const report=await response.json(); state.aclAudit=report; const summary=report.summary||{};
    $("#acl-match").textContent=summary.match||0; $("#acl-missing").textContent=summary.missing||0; $("#acl-excess").textContent=summary.excess||0; $("#acl-errors").textContent=summary.errors||0;
    const badge=$("#acl-overall"),status=report.overall||"NOT_RUN"; badge.textContent=status.replace("_"," "); badge.className=`audit-badge ${status.toLowerCase().replace("_","-")}`;
    $("#acl-audit-title").textContent=status==="NOT_RUN"?"尚未執行稽核":status==="PASS"?"實際 ACL 與規劃一致":status==="REVIEW"?"發現 ACL 差異，需管理者檢查":"部分 Nucleus 路徑無法讀取";
    $("#acl-audit-time").textContent=report.auditedAt?`${new Date(report.auditedAt).toLocaleString("zh-TW")} · ${report.groups?.filter(item=>item.status==="FOUND").length||0}/${report.groups?.length||0} 群組可讀取`:"請在 Omniverse Extension 執行 Audit Nucleus ACLs";
    if($("#acl-detail-dialog").open&&!state.aclDetailHistorical)renderAclDetails(state.aclFilter);
    loadAclHistory();
  } catch(error) { $("#acl-audit-title").textContent="ACL 稽核通道離線"; $("#acl-audit-time").textContent=error.message; }
}
async function loadAclHistory(){
  try{
    const days=$("#acl-history-range").value,response=await fetch(`/api/nucleus/audit/history?days=${days}&limit=60`,{cache:"no-store"});if(!response.ok)throw new Error(`HTTP ${response.status}`);const payload=await response.json();state.aclHistory=payload.snapshots||[];renderAclHistory();
  }catch(error){$("#acl-history-list").innerHTML=`<div class="acl-history-empty">歷史資料通道離線 · ${escapeHtml(error.message)}</div>`;}
}
function renderAclHistory(){
  const snapshots=state.aclHistory,latest=snapshots[0],drift=latest?.drift||{};$("#acl-risk-score").textContent=drift.riskScore||0;$("#acl-risk-delta").textContent=drift.riskDelta>0?`+${drift.riskDelta}`:drift.riskDelta||0;$("#acl-drift-new").textContent=drift.new||0;$("#acl-drift-resolved").textContent=drift.resolved||0;
  const points=AclTrendCore.points(snapshots),line=points.map(item=>`${item.x.toFixed(1)},${item.y.toFixed(1)}`).join(" ");$("#acl-trend-line").setAttribute("points",line);$("#acl-trend-points").innerHTML=points.map(item=>`<circle cx="${item.x.toFixed(1)}" cy="${item.y.toFixed(1)}" r="4"><title>${new Date(item.receivedAt).toLocaleString("zh-TW")} · 風險 ${item.risk}</title></circle>`).join("");$("#acl-trend-empty").hidden=snapshots.length>=2;
  $("#acl-history-list").innerHTML=snapshots.length?snapshots.slice(0,10).map((item,index)=>`<button data-acl-snapshot="${item.snapshotId}"><time>${new Date(item.receivedAt).toLocaleString("zh-TW")}</time><span class="audit-badge ${item.overall.toLowerCase()}">${item.overall}</span><b>風險 ${item.drift?.riskScore||0}</b><small>${item.drift?.baseline?"基準 Snapshot":`${AclTrendCore.trendLabel(item.drift?.riskDelta)} · 新增 ${item.drift?.new||0} · 解除 ${item.drift?.resolved||0}`}</small><i>${index===0?"LATEST":"VIEW"}</i></button>`).join(""):"<div class=\"acl-history-empty\">尚無 ACL 稽核歷史</div>";
  document.querySelectorAll("[data-acl-snapshot]").forEach(button=>button.addEventListener("click",()=>openHistorySnapshot(button.dataset.aclSnapshot)));
  const options=snapshots.map(item=>`<option value="${item.snapshotId}">${new Date(item.receivedAt).toLocaleString("zh-TW")} · ${item.overall} · Risk ${item.drift?.riskScore||0}</option>`).join("");$("#governance-snapshot").innerHTML=`<option value="latest">最新稽核</option>${options}`;
}
async function openHistorySnapshot(snapshotId){
  try{const response=await fetch(`/api/nucleus/audit/history/${snapshotId}`,{cache:"no-store"});if(!response.ok)throw new Error(`HTTP ${response.status}`);const report=await response.json();openAclDetails(AclTrendCore.preferredFilter(report),report,true);}catch(error){toast(`無法載入歷史 Snapshot：${error.message}`);}
}
function renderAclDetails(filter){
  state.aclFilter=filter; const report=state.aclDetailReport||state.aclAudit,labels={match:"一致",missing:"缺少或權限不足",excess:"過度授權",errors:"讀取錯誤"}; const rows=AclDetailCore.details(report,filter);
  $("#acl-detail-title").textContent=`${labels[filter]}明細`; $("#acl-detail-filter").textContent=labels[filter]; $("#acl-detail-count").textContent=`${rows.length} 筆`; $("#acl-detail-subtitle").textContent=report?.auditedAt?`${new Date(report.auditedAt).toLocaleString("zh-TW")} · ${state.aclDetailHistorical?"歷史 Snapshot":"最新"} · 唯讀稽核報告`:"尚未執行稽核";
  $("#acl-detail-body").innerHTML=rows.map(row=>`<tr><td><strong>${escapeHtml(row.layer)}</strong><small title="${escapeHtml(row.url)}">${escapeHtml(row.url)}</small></td><td>${escapeHtml(row.group)}</td><td><code>${escapeHtml(row.expected)}</code></td><td><code>${escapeHtml(row.actual)}</code></td><td><span class="acl-result ${row.status.toLowerCase().replaceAll("_","-")}">${escapeHtml(row.status)}</span></td><td>${escapeHtml(row.reason)}</td></tr>`).join("");
  $("#acl-detail-empty").hidden=rows.length>0; $("#acl-detail-body").closest("table").hidden=rows.length===0;
}
function escapeHtml(value){const node=document.createElement("span");node.textContent=String(value??"");return node.innerHTML;}
function openAclDetails(filter,report=null,historical=false){state.aclDetailReport=report;state.aclDetailHistorical=historical;renderAclDetails(filter);const dialog=$("#acl-detail-dialog");if(!dialog.open)dialog.showModal();}

const changeAttributes={operations:["operations:assignedGate","xformOp:translate","live:passengerLoadPercent","live:timeCode","live:phase","live:conflict"],ground:["live:passengerLoadPercent","live:conflict"],facilities:["operations:closed"]};
function updateChangeAttributes(){const department=$("#change-department").value,values=changeAttributes[department]||[];$("#change-attribute").innerHTML=values.map(value=>`<option>${value}</option>`).join("");}
function updateGovernanceAccess(){
  const management=state.role==="management",department=$("#change-department")?.value;$("#set-baseline").disabled=!management;
  document.querySelectorAll("[data-export-format]").forEach(button=>button.disabled=!state.aclAudit?.snapshotId&&!state.aclHistory.length);
  if($("#submit-change"))$("#submit-change").disabled=!department||state.role!==department;
  if($("#change-department"))$("#change-department").disabled=!['operations','ground','facilities'].includes(state.role);
  document.querySelectorAll("[data-governance-action]").forEach(button=>button.disabled=!management);
}
async function postJson(url,payload){const headers={"Content-Type":"application/json"};if(state.csrfToken)headers["X-CSRF-Token"]=state.csrfToken;const response=await fetch(url,{method:"POST",headers,body:JSON.stringify(payload)}),result=await response.json();if(!response.ok)throw new Error(result.error||`HTTP ${response.status}`);return result;}
function selectedSnapshot(){return $("#governance-snapshot").value||"latest";}
function exportAudit(format){const snapshot=selectedSnapshot();window.location.href=`/api/nucleus/audit/export?format=${encodeURIComponent(format)}&snapshot=${encodeURIComponent(snapshot)}`;}
async function setBaseline(){try{const snapshot=selectedSnapshot();if(snapshot==="latest"){if(!state.aclAudit?.snapshotId)throw new Error("尚無可設定的稽核 Snapshot");}const id=snapshot==="latest"?state.aclAudit.snapshotId:snapshot;await postJson("/api/nucleus/audit/baseline",{snapshotId:id});toast("正式 ACL Baseline 已更新");loadGovernance();}catch(error){toast(`Baseline 設定失敗：${error.message}`);}}
async function loadGovernance(){
  try{const [baselineResponse,alertsResponse,changesResponse]=await Promise.all([fetch("/api/nucleus/audit/baseline",{cache:"no-store"}),fetch("/api/nucleus/audit/alerts",{cache:"no-store"}),fetch("/api/governance/changes",{cache:"no-store"})]);state.baseline=await baselineResponse.json();const alertPayload=await alertsResponse.json(),changePayload=await changesResponse.json();state.alerts=alertPayload.alerts||[];state.changeRequests=changePayload.requests||[];renderGovernance(alertPayload.unread||0);}catch(error){$("#baseline-detail").textContent=`治理 API 離線 · ${error.message}`;}
}
function renderGovernance(unread){
  $("#baseline-state").textContent=state.baseline?.snapshotId?"BASELINE SET":"NO BASELINE";$("#baseline-detail").textContent=state.baseline?.snapshotId?`${state.baseline.snapshotId.slice(0,12)} · ${new Date(state.baseline.selectedAt).toLocaleString("zh-TW")} · Risk ${state.baseline.riskScore}`:"尚未指定正式 ACL 基準版本";
  $("#alert-count").textContent=`${unread} UNREAD`;$("#governance-alerts").innerHTML=state.alerts.length?state.alerts.slice(0,5).map(item=>`<article class="governance-alert ${item.acknowledged?"acknowledged":""}"><span>${item.severity}</span><div><strong>${escapeHtml(item.title)}</strong><small>${escapeHtml(item.issue?.subject||item.issue?.url||"")} · ${new Date(item.createdAt).toLocaleString("zh-TW")}</small></div>${item.acknowledged?"<i>ACK</i>":`<button data-alert-ack="${item.id}" data-governance-action>確認</button>`}</article>`).join(""):"<div class=\"governance-empty\">尚無高風險告警</div>";
  if(unread>state.alertUnreadSeen){toast(`發現 ${unread} 項高風險 ACL 告警`);state.alertUnreadSeen=unread;}
  document.querySelectorAll("[data-alert-ack]").forEach(button=>button.addEventListener("click",()=>acknowledgeAlert(button.dataset.alertAck)));
  const pending=state.changeRequests.filter(item=>item.status==="PENDING").length;$("#pending-change-count").textContent=pending;$("#change-request-list").innerHTML=state.changeRequests.length?state.changeRequests.map(item=>`<article class="change-request"><header><span>${escapeHtml(item.departmentLabel)}</span><strong>${escapeHtml(item.title)}</strong><i class="change-status ${item.status.toLowerCase().replaceAll("_","-")}">${item.status}</i></header><code>${escapeHtml(item.primPath)} · ${escapeHtml(item.attribute)} = ${escapeHtml(Array.isArray(item.value)?item.value.join(", "):item.value)}</code><p>${escapeHtml(item.reason)}</p><small>${new Date(item.createdAt).toLocaleString("zh-TW")} · ${escapeHtml(item.requestedBy)}</small><div class="change-actions">${item.status==="PENDING"?`<button data-change-id="${item.id}" data-change-action="approve" data-governance-action>核准</button><button data-change-id="${item.id}" data-change-action="reject" data-governance-action>駁回</button>`:""}${item.status==="APPROVED_NOT_MERGED"?`<button data-change-id="${item.id}" data-change-action="merge" data-governance-action class="accent-action">合併至 Review Stage</button>`:""}</div></article>`).join(""):"<div class=\"governance-empty\">尚無變更申請</div>";
  document.querySelectorAll("[data-change-action]").forEach(button=>button.addEventListener("click",()=>decideChange(button.dataset.changeId,button.dataset.changeAction)));updateGovernanceAccess();
}
async function acknowledgeAlert(id){try{await postJson(`/api/nucleus/audit/alerts/${id}/acknowledge`,{});loadGovernance();}catch(error){toast(`告警確認失敗：${error.message}`);}}
async function decideChange(id,action){try{if(action==="merge")await postJson(`/api/governance/changes/${id}/merge`,{});else await postJson(`/api/governance/changes/${id}/decision`,{action,comment:"Reviewed in governance console"});toast(action==="merge"?"已加入 Review Stage":action==="approve"?"申請已核准、簽章並產生候選 Layer":"申請已駁回");loadGovernance();loadEnterpriseStatus();}catch(error){toast(`審核操作失敗：${error.message}`);}}
async function submitChange(event){event.preventDefault();try{await postJson("/api/governance/changes",{title:$("#change-title").value,reason:$("#change-reason").value,primPath:$("#change-prim").value,attribute:$("#change-attribute").value,value:$("#change-value").value});toast("USD 變更申請已送出");event.currentTarget.reset();updateChangeAttributes();loadGovernance();loadEnterpriseStatus();}catch(error){toast(`送審失敗：${error.message}`);}}
async function login(event){event.preventDefault();try{const result=await postJson("/api/auth/login",{username:$("#login-username").value,password:$("#login-password").value});state.identity=result.user;state.csrfToken=result.csrfToken;state.role=result.user.role;$("#login-dialog").close();renderIdentity();renderPermissions();$("#change-department").value=["operations","ground","facilities"].includes(state.role)?state.role:"operations";updateChangeAttributes();loadGovernance();loadEnterpriseStatus();toast(`已登入：${result.user.displayName}`);}catch(error){toast(`登入失敗：${error.message}`);}}
async function logout(){try{await postJson("/api/auth/logout",{});state.identity=null;state.csrfToken=null;state.role="viewer";renderIdentity();renderPermissions();loadEnterpriseStatus();toast("已安全登出");}catch(error){toast(`登出失敗：${error.message}`);}}
async function loadEnterpriseStatus(){try{const [stagingResponse,readyResponse]=await Promise.all([fetch("/api/nucleus/staging",{cache:"no-store"}),fetch("/api/enterprise/readiness",{cache:"no-store"})]),staging=await stagingResponse.json(),ready=await readyResponse.json();if(!stagingResponse.ok)throw new Error(staging.error);$("#staging-state").textContent=staging.state||"NOT PUBLISHED";$("#staging-target").textContent=staging.target||staging.config?.publishMode||"DRY RUN";renderReadiness(ready);const webhook=ready.checks?.find(item=>item.id==="webhook");$("#enterprise-notify").textContent=webhook?.ok?"CONNECTED":"NOT CONFIGURED";if(state.role==="management"){const [ledgerResponse,promotionResponse]=await Promise.all([fetch("/api/governance/ledger",{cache:"no-store"}),fetch("/api/governance/promotions",{cache:"no-store"})]),ledger=await ledgerResponse.json(),promotions=await promotionResponse.json();if(!ledgerResponse.ok)throw new Error(ledger.error);$("#ledger-integrity").textContent=ledger.integrity?.ok?`VERIFIED · ${ledger.integrity.count} EVENTS`:"INTEGRITY ERROR";state.promotions=promotions.promotions||[];renderPromotions();loadAgentJobs();loadAgentFleet();loadWorkloadIdentities();loadEnvironmentProfiles();}else{$("#ledger-integrity").textContent="MANAGEMENT ONLY";state.promotions=[];state.connectionJobs=[];state.agentFleet=null;state.workloadIdentities=[];state.workloadIdentitySummary=null;state.environmentProfiles=[];renderPromotions();renderAgentJobs();renderAgentFleet();renderWorkloadIdentities();renderEnvironmentProfiles();}}catch(error){$("#ledger-integrity").textContent=state.identity?"OFFLINE":"MANAGEMENT ONLY";renderReadiness(null);}const management=state.role==="management";["#prepare-staging","#retry-notifications","#request-staging","#request-production","#request-rollback","#sync-siem","#generate-config","#test-connectivity","#queue-agent-job","#run-demo-agent","#seed-demo-fleet"].forEach(selector=>$(selector).disabled=!management);document.querySelectorAll("[data-environment-action]").forEach(button=>button.disabled=!management);}
async function prepareStaging(){try{const result=await postJson("/api/nucleus/staging/prepare",{});$("#staging-state").textContent=result.state;$("#staging-target").textContent=result.target||"NUCLEUS URL NOT CONFIGURED";toast("Staging 發佈清單已準備；Production 未修改");loadEnterpriseStatus();}catch(error){toast(`Staging 準備失敗：${error.message}`);}}
function renderReadiness(ready){$("#readiness-score").textContent=ready?`${ready.score}%`:"0%";$("#readiness-summary").textContent=ready?`${ready.passed}/${ready.total} 項通過 · ${ready.ready?"可進入正式部署":"尚有必要條件未完成"}`:"登入後執行檢查";$("#readiness-checks").innerHTML=ready?.checks?.map(item=>`<article class="readiness-check ${item.ok?"pass":""}"><header><span>${item.ok?"PASS":"ACTION"}</span><strong>${escapeHtml(item.label)}</strong></header><small>${escapeHtml(typeof item.detail==="object"?JSON.stringify(item.detail):item.detail)}</small><details ${item.ok?"":"open"}><summary>設定引導 · ${escapeHtml(item.guide.platform)}</summary><ol>${item.guide.steps.map(step=>`<li>${escapeHtml(step)}</li>`).join("")}</ol><pre>${escapeHtml(item.guide.env)}</pre><button data-copy-readiness="${escapeHtml(item.guide.env)}">複製環境變數模板</button></details></article>`).join("")||"<div class=\"governance-empty\">登入後檢查正式部署必要條件</div>";document.querySelectorAll("[data-copy-readiness]").forEach(button=>button.addEventListener("click",()=>copyReadinessTemplate(button)));}
async function copyReadinessTemplate(button){const value=button.dataset.copyReadiness;try{await navigator.clipboard.writeText(value);toast("環境變數模板已複製；請在 Secret Manager 填入實際值");}catch(error){const area=document.createElement("textarea");area.value=value;document.body.appendChild(area);area.select();document.execCommand("copy");area.remove();toast("環境變數模板已複製");}}
function renderPromotions(){$("#promotion-list").innerHTML=state.promotions.length?state.promotions.map(item=>`<article class="promotion-item"><span>${escapeHtml(item.target)} · ${escapeHtml(item.kind)}</span><div><strong>${escapeHtml(item.id)} · ${item.approvals.length}/2 核准</strong><small>${escapeHtml(item.requestedBy)} · ${item.canary?`Canary ${item.canary.ok?"PASS":"FAILED"}`:new Date(item.requestedAt).toLocaleString("zh-TW")}</small></div><div><i>${escapeHtml(item.status)}</i>${["PENDING_APPROVAL","APPROVED"].includes(item.status)?`<button data-promotion-approve="${item.id}">核准</button>`:""}</div></article>`).join(""):"<div class=\"governance-empty\">尚無發布申請</div>";document.querySelectorAll("[data-promotion-approve]").forEach(button=>button.addEventListener("click",()=>approvePromotion(button.dataset.promotionApprove)));}
async function requestPromotion(target,kind="PROMOTE"){try{await postJson("/api/governance/promotions",{target,kind,rollbackTo:kind==="ROLLBACK"?"previous-production":null});toast(kind==="ROLLBACK"?"回復申請已建立":"發布申請已建立");loadEnterpriseStatus();}catch(error){toast(`發布申請失敗：${error.message}`);}}
async function approvePromotion(id){try{await postJson(`/api/governance/promotions/${id}/approve`,{});toast("已完成一位管理者簽核");loadEnterpriseStatus();}catch(error){toast(`簽核失敗：${error.message}`);}}
async function retryNotifications(){try{const result=await postJson("/api/notifications/retry",{force:true});toast(`告警重送完成：${result.deliveries.length} 筆`);loadEnterpriseStatus();}catch(error){toast(`重送失敗：${error.message}`);}}
async function syncSiem(){try{const result=await postJson("/api/siem/sync",{});toast(result.mode==="DISABLED"?"尚未設定 SIEM Connector":`SIEM 已同步 ${result.sent} 筆`);loadEnterpriseStatus();}catch(error){toast(`SIEM 同步失敗：${error.message}`);}}
function updateConfigFields(){const okta=$("#config-provider").value==="okta",siem=$("#config-siem").value,label=$("#config-authority-label"),input=$("#config-authority");label.firstChild.textContent=okta?"Okta Domain":"Tenant ID";input.value=okta?"company.okta.com":"00000000-0000-0000-0000-000000000000";const siemLabel=$("#config-siem-label"),siemInput=$("#config-siem-identifier");siemLabel.firstChild.textContent=siem==="splunk"?"Splunk HEC 主機":"Sentinel Workspace ID";siemLabel.hidden=siem==="none";siemInput.required=siem!=="none";siemInput.value=siem==="splunk"?"splunk.company.example":siem==="sentinel"?"22222222-2222-2222-2222-222222222222":"";}
function configPayload(){const provider=$("#config-provider").value,authority=$("#config-authority").value.trim();return {provider,tenantId:provider==="entra"?authority:"",oktaDomain:provider==="okta"?authority:"",clientId:$("#config-client-id").value.trim(),nucleusHost:$("#config-nucleus-host").value.trim(),projectPath:$("#config-project-path").value.trim(),kitImage:$("#config-kit-image").value.trim(),siem:$("#config-siem").value,siemIdentifier:$("#config-siem-identifier").value.trim()};}
async function generateConfigBundle(event){event.preventDefault();try{const headers={"Content-Type":"application/json","X-CSRF-Token":state.csrfToken||""},response=await fetch("/api/deployment/config-bundle",{method:"POST",headers,body:JSON.stringify(configPayload())});if(!response.ok){const error=await response.json();throw new Error(error.error||`HTTP ${response.status}`);}const blob=await response.blob(),url=URL.createObjectURL(blob),link=document.createElement("a");link.href=url;link.download="airport-deployment-config.zip";document.body.appendChild(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);toast("設定 ZIP 已產生；敏感值仍保留為 Secret Manager placeholder");loadEnterpriseStatus();}catch(error){toast(`設定檔產生失敗：${error.message}`);}}
function renderConnectivity(result){const labels={PASS:"PASS",ACTION:"ACTION",FAIL:"FAIL",SKIPPED:"SKIP"};$("#connectivity-results").innerHTML=`<div class="connectivity-summary ${result.overall.toLowerCase()}"><div><span>CONNECTIVITY PREFLIGHT</span><strong>${result.score}% · ${result.passed}/${result.total} 通過</strong></div><b>${result.overall}</b><small>${escapeHtml(result.notice)}</small></div><div class="connectivity-grid">${result.checks.map(item=>`<article class="connectivity-check ${item.status.toLowerCase()}"><header><span>${labels[item.status]}</span><strong>${escapeHtml(item.label)}</strong>${item.latencyMs!==null?`<i>${item.latencyMs} ms</i>`:""}</header><code>${escapeHtml(item.target)}</code><p>${escapeHtml(item.detail)}</p><small>${escapeHtml(item.remediation)}</small></article>`).join("")}</div>`;}
async function testConnectivity(){const button=$("#test-connectivity");button.disabled=true;button.textContent="測試中…";$("#connectivity-results").innerHTML='<div class="connectivity-empty">正在驗證設定與核准端點；不會保存輸入或憑證…</div>';try{const result=await postJson("/api/deployment/connectivity-check",configPayload());renderConnectivity(result);toast(result.overall==="PASS"?"連線 Preflight 全數通過":result.overall==="FAIL"?"有連線測試失敗，請查看明細":"設定有效；仍有正式目標或 allowlist 待完成");}catch(error){$("#connectivity-results").innerHTML=`<div class="connectivity-empty danger">Preflight 失敗：${escapeHtml(error.message)}</div>`;toast(`連線測試失敗：${error.message}`);}finally{button.disabled=state.role!=="management";button.textContent="測試設定與連線";}}
async function loadAgentJobs(){if(state.role!=="management"){state.connectionJobs=[];renderAgentJobs();return;}try{const response=await fetch("/api/deployment/agent/jobs",{cache:"no-store"}),result=await response.json();if(!response.ok)throw new Error(result.error);state.connectionJobs=result.jobs||[];state.agentDemoAvailable=Boolean(result.demoAvailable);renderAgentJobs();}catch(error){$("#agent-job-list").innerHTML=`<div class="connectivity-empty danger">Agent 工作狀態離線：${escapeHtml(error.message)}</div>`;}}
function renderFleetAttestation(){const root=$("#agent-fleet"),summary=state.agentFleet?.summary||{},bar=root.querySelector(".fleet-maintenance-summary");if(!bar)return;root.querySelector(".fleet-attestation-summary")?.remove();bar.insertAdjacentHTML("afterend",`<div class="fleet-attestation-summary"><span><small>ATTESTED</small><strong>${summary.attested||0}</strong></span><span><small>ATTESTATION REVIEW</small><strong>${summary.attestationReview||0}</strong></span><span><small>STRICT VERIFIER</small><strong>${summary.attestationVerifier||0}</strong></span></div>`);root.querySelectorAll(".fleet-agent").forEach((card,index)=>{const agent=state.agentFleet.agents[index],status=agent?.attestationStatus||"UNKNOWN",assessment=agent?.attestationAssessment||{},verification=assessment.verification||{},existing=card.querySelector(".fleet-attestation");existing?.remove();const badge=document.createElement("span");badge.className=`fleet-attestation ${status.toLowerCase()}`;badge.textContent=`ATTEST ${status}`;badge.title=assessment.reasons?.length?assessment.reasons.join(" · "):(verification.status?`Verifier ${verification.status} · ${verification.mode}`:"Image signature · SBOM · Kit · host trust verified");card.querySelector("footer")?.appendChild(badge);});}
async function loadAgentFleet(){if(state.role!=="management"){state.agentFleet=null;renderAgentFleet();renderMaintenanceWindowAgents();return;}try{const response=await fetch("/api/deployment/agent/fleet",{cache:"no-store"}),result=await response.json();if(!response.ok)throw new Error(result.error);state.agentFleet=result;state.fleetDemoAvailable=Boolean(result.demoAvailable);renderAgentFleet();renderFleetAttestation();renderAgentJobs();renderMaintenanceWindowAgents();loadMaintenanceWindows();loadMaintenanceEvidence();}catch(error){$("#agent-fleet").innerHTML=`<div class="connectivity-empty danger">Fleet Health 離線：${escapeHtml(error.message)}</div>`;}}
function maintenanceLocalTime(offsetMinutes){const value=new Date(Date.now()+offsetMinutes*60000);const pad2=item=>String(item).padStart(2,"0");return `${value.getFullYear()}-${pad2(value.getMonth()+1)}-${pad2(value.getDate())}T${pad2(value.getHours())}:${pad2(value.getMinutes())}`;}
function initializeMaintenanceWindowDefaults(){const start=$("#maintenance-window-start"),end=$("#maintenance-window-end");if(start&&!start.value)start.value=maintenanceLocalTime(1);if(end&&!end.value)end.value=maintenanceLocalTime(61);}
function renderMaintenanceWindowAgents(){const root=$("#maintenance-window-agents");if(!root)return;const agents=state.agentFleet?.agents||[];if(!agents.length){root.innerHTML="<span>載入 Fleet 後選擇</span>";return;}root.innerHTML=agents.map(agent=>`<label title="${escapeHtml(agent.attestationAssessment?.reasons?.join(" · ")||"Attestation verified")}"><input type="checkbox" data-maint-agent="${escapeHtml(agent.agentId)}" ${agent.health==="ONLINE"&&agent.schedulingState==="ACTIVE"?"checked":""} ${agent.health==="OFFLINE"?"disabled":""}>${escapeHtml(agent.agentId)} · ${escapeHtml(agent.health)}</label>`).join("");}
function updateMaintenanceAccess(){const management=state.role==="management";const create=$("#create-maintenance-window");if(create)create.disabled=!management;document.querySelectorAll("[data-maintenance-export], [data-maint-window-action]").forEach(button=>button.disabled=!management);}
async function loadMaintenanceWindows(){if(state.role!=="management"){state.maintenanceWindows=[];renderMaintenanceWindows();return;}try{const response=await fetch("/api/deployment/maintenance-windows",{cache:"no-store"}),result=await response.json();if(!response.ok)throw new Error(result.error);state.maintenanceWindows=result.windows||[];renderMaintenanceWindows();}catch(error){$("#maintenance-window-list").innerHTML=`<div class="connectivity-empty danger">維護時窗離線：${escapeHtml(error.message)}</div>`;}}
function renderMaintenanceWindows(){const root=$("#maintenance-window-list");if(!root)return;initializeMaintenanceWindowDefaults();if(!state.maintenanceWindows.length){root.innerHTML='<div class="connectivity-empty">尚無維護時窗；先選擇 Agent 並建立預約</div>';updateMaintenanceAccess();return;}root.innerHTML=state.maintenanceWindows.slice(0,8).map(window=>{const display=window.displayState||window.state,batches=window.batches||[];return `<article class="maintenance-window-card"><header><strong>${escapeHtml(window.name)}</strong><span class="${display.toLowerCase()}">${escapeHtml(display)}</span></header><div class="maintenance-window-meta"><span>${new Date(window.startAt).toLocaleString("zh-TW")} → ${new Date(window.endAt).toLocaleString("zh-TW")}</span><span>${escapeHtml(window.policy)}</span><span>MAX ${window.maxUnavailable}</span><span>${window.agentIds.length} AGENTS</span></div><small>${escapeHtml(window.reason)} · 建立者 ${escapeHtml(window.createdBy)}</small>${batches.length?`<div class="maintenance-window-batches">${batches.map(batch=>{const blocked=(batch.blocked||[]).map(item=>item.reason).filter(Boolean);return `<span class="${batch.state.toLowerCase()}">B${batch.index} ${escapeHtml(batch.agentIds.join(", "))} · ${escapeHtml(batch.state)}${batch.warnings?.length?` · ${escapeHtml(batch.warnings.join(", "))}`:""}${blocked.length?` · ${escapeHtml(blocked.join(", "))}`:""}</span>`;}).join("")}</div>`:"<small>尚未規劃批次</small>"}<footer><button data-maint-window-action="plan" data-maint-window-id="${window.id}">${batches.length?"重新規劃":"產生批次計畫"}</button>${batches.some(batch=>batch.state!=="COMPLETED")?`<button class="accent" data-maint-window-action="advance" data-maint-window-id="${window.id}">執行下一批</button>`:""}</footer></article>`;}).join("");root.querySelectorAll("[data-maint-window-action]").forEach(button=>button.addEventListener("click",()=>handleMaintenanceWindowAction(button)));updateMaintenanceAccess();}
function maintenanceWindowPayload(){const agentIds=[...document.querySelectorAll("[data-maint-agent]:checked")].map(input=>input.dataset.maintAgent);return {name:$("#maintenance-window-name").value.trim(),startAt:new Date($("#maintenance-window-start").value).toISOString(),endAt:new Date($("#maintenance-window-end").value).toISOString(),agentIds,policy:$("#maintenance-window-policy").value,maxUnavailable:Number($("#maintenance-window-max").value),reason:$("#maintenance-window-reason").value.trim()};}
async function createMaintenanceWindow(event){event.preventDefault();const button=$("#create-maintenance-window"),original=button.textContent;button.disabled=true;button.textContent="建立中…";try{const result=await postJson("/api/deployment/maintenance-windows",maintenanceWindowPayload());toast(`維護時窗已建立：${result.window.name}`);await loadMaintenanceWindows();}catch(error){toast(`維護時窗建立失敗：${error.message}`);}finally{button.disabled=state.role!=="management";button.textContent=original;}}
async function handleMaintenanceWindowAction(button){const action=button.dataset.maintWindowAction,id=button.dataset.maintWindowId;button.disabled=true;try{const result=await postJson(`/api/deployment/maintenance-windows/${id}/${action}`,{});if(action==="plan")toast(`已產生 ${result.window.batches.length} 個維護批次`);else if(result.blocked?.length)toast(`批次暫停：${result.blocked.length} 個 Agent／工作需要處理`);else toast(result.window.state==="COMPLETED"?"維護時窗全部完成":"已執行下一個維護批次");await Promise.all([loadMaintenanceWindows(),loadAgentFleet()]);}catch(error){toast(`維護時窗操作被阻擋：${error.message}`);}finally{button.disabled=false;}}
async function loadMaintenanceEvidence(){if(state.role!=="management"){state.maintenanceEvidence=null;renderMaintenanceEvidence();return;}try{const response=await fetch("/api/deployment/maintenance-evidence",{cache:"no-store"}),result=await response.json();if(!response.ok)throw new Error(result.error);state.maintenanceEvidence=result;renderMaintenanceEvidence();}catch(error){$("#maintenance-evidence-summary").innerHTML=`<span>證據通道離線 · ${escapeHtml(error.message)}</span>`;}}
function renderMaintenanceEvidence(){const root=$("#maintenance-evidence-summary"),evidence=state.maintenanceEvidence;if(!root)return;if(!evidence){root.innerHTML="<span>管理者登入後載入證據統計</span>";updateMaintenanceAccess();return;}const summary=evidence.summary||{},integrity=evidence.ledgerIntegrity||{};root.innerHTML=`<span>LEDGER <strong>${integrity.ok?"VERIFIED":"INTEGRITY ERROR"}</strong></span><span>EVENTS <strong>${evidence.records?.length||0}</strong></span><span>CORDON <strong>${summary.cordon||0}</strong></span><span>TRANSFER <strong>${summary.transfers||0}</strong></span><span>COMPLETE <strong>${summary.completed||0}</strong></span><span>UNCORDON <strong>${summary.uncordon||0}</strong></span><span>PACKAGE <strong>${(evidence.packageSha256||"—").slice(0,12)}…</strong></span>`;updateMaintenanceAccess();}
async function exportMaintenanceEvidence(format){try{const response=await fetch("/api/deployment/maintenance-evidence/export",{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":state.csrfToken||""},body:JSON.stringify({format})});if(!response.ok){const error=await response.json();throw new Error(error.error||`HTTP ${response.status}`);}const blob=await response.blob(),url=URL.createObjectURL(blob),link=document.createElement("a");link.href=url;link.download=`agent-maintenance-evidence.${format}`;document.body.appendChild(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);toast(`維護證據 ${format.toUpperCase()} 已匯出`);await loadMaintenanceEvidence();}catch(error){toast(`維護證據匯出失敗：${error.message}`);}}
async function loadWorkloadIdentities(){if(state.role!=="management"){state.workloadIdentities=[];state.workloadIdentitySummary=null;renderWorkloadIdentities();return;}try{const response=await fetch("/api/deployment/workload-identities",{cache:"no-store"}),result=await response.json();if(!response.ok)throw new Error(result.error);state.workloadIdentities=result.identities||[];state.workloadIdentitySummary=result.summary||{};state.workloadGatewayConfigured=Boolean(result.gatewayConfigured);state.workloadLegacyAllowed=Boolean(result.legacySharedTokenAllowed);renderWorkloadIdentities();}catch(error){$("#workload-identity-list").innerHTML=`<div class="connectivity-empty danger">Workload Identity Registry 離線：${escapeHtml(error.message)}</div>`;}}
function workloadBinding(identity){return (identity.credentials||[]).find(item=>item.id===identity.activeCredentialId)||(identity.credentials||[]).at(-1)||{};}
function renderWorkloadIdentities(){const summary=state.workloadIdentitySummary||{},root=$("#workload-identity-list"),gateway=$("#workload-gateway-state"),legacy=$("#legacy-token-state");gateway.textContent=state.workloadGatewayConfigured?"GATEWAY TRUST READY":"GATEWAY NOT CONFIGURED";gateway.classList.toggle("safe",state.workloadGatewayConfigured);legacy.textContent=state.workloadLegacyAllowed?"LEGACY TOKEN ON":"LEGACY TOKEN OFF";legacy.classList.toggle("safe",!state.workloadLegacyAllowed);legacy.classList.toggle("danger",state.workloadLegacyAllowed);$("#workload-identity-summary").innerHTML=`<span><small>TOTAL</small><strong>${summary.total||0}</strong></span><span class="active"><small>ACTIVE</small><strong>${summary.active||0}</strong></span><span><small>mTLS</small><strong>${summary.mtls||0}</strong></span><span><small>OIDC</small><strong>${summary.oidc||0}</strong></span><span class="due"><small>ROTATE DUE</small><strong>${summary.rotationDue||0}</strong></span><span class="revoked"><small>REVOKED</small><strong>${summary.revoked||0}</strong></span>`;if(!state.workloadIdentities.length){root.innerHTML='<div class="connectivity-empty">管理者登入後載入 Agent Workload Identity</div>';return;}root.innerHTML=state.workloadIdentities.map(identity=>{const binding=workloadBinding(identity),bindingLabel=identity.method==="MTLS"?`SHA256 ${(binding.fingerprintSha256||"—").slice(0,16)}…`:`SUB ${binding.subject||"—"}`,production=identity.productionEligible?"PRODUCTION ELIGIBLE":identity.demo?"DEMO ONLY":"NOT PRODUCTION READY";return `<article class="workload-identity ${identity.state.toLowerCase()} ${identity.rotationDue?"rotation-due":""}"><header><div><span>${escapeHtml(identity.environment)} · ${escapeHtml(identity.method)}</span><strong>${escapeHtml(identity.agentId)}</strong></div><b>${escapeHtml(identity.state)}</b></header><code title="${escapeHtml(identity.workloadId)}">${escapeHtml(identity.workloadId)}</code><div class="workload-binding"><span>CREDENTIAL<strong>${escapeHtml(identity.activeCredentialId||"NONE")}</strong></span><span>EXPIRES<strong>${identity.daysRemaining} DAYS</strong></span><span>TRUST<strong>${escapeHtml(production)}</strong></span></div><small>${escapeHtml(bindingLabel)}</small><footer><span>${identity.rotationDue?"ROTATION DUE":"ROTATION HEALTHY"}</span>${identity.demo&&identity.state==="ACTIVE"?`<button data-workload-action="rotate" data-workload-id="${identity.id}">輪替 Demo 憑證</button><button class="danger" data-workload-action="revoke" data-workload-id="${identity.id}">立即撤銷</button>`:""}</footer></article>`;}).join("");root.querySelectorAll("[data-workload-action]").forEach(button=>button.addEventListener("click",()=>handleWorkloadIdentityAction(button)));}
async function handleWorkloadIdentityAction(button){const action=button.dataset.workloadAction,id=button.dataset.workloadId,original=button.textContent;button.disabled=true;button.textContent="處理中…";try{await postJson(`/api/deployment/workload-identities/${id}/${action}`,action==="revoke"?{reason:"Demo manager revocation test"}:{});toast(action==="rotate"?"Demo Workload 憑證已輪替；舊綁定進入短暫寬限":"Workload Identity 已撤銷，該 Agent 不再具工作資格");await Promise.all([loadWorkloadIdentities(),loadAgentFleet(),loadAgentJobs()]);}catch(error){toast(`Workload Identity 操作失敗：${error.message}`);}finally{button.disabled=state.role!=="management";button.textContent=original;}}
function fleetAgent(agentId){return state.agentFleet?.agents?.find(item=>item.agentId===agentId);}
function renderAgentFleetLegacy(){const root=$("#agent-fleet"),demoButton=$("#seed-demo-fleet");if(demoButton)demoButton.hidden=!state.fleetDemoAvailable;if(!state.agentFleet){root.innerHTML='<div class="connectivity-empty">管理者登入後載入 Agent Fleet Health</div>';return;}const fleet=state.agentFleet,summary=fleet.summary||{},alerts=fleet.alerts||[];root.innerHTML=`<div class="fleet-summary"><span><small>TOTAL</small><strong>${summary.total||0}</strong></span><span class="online"><small>ONLINE</small><strong>${summary.online||0}</strong></span><span><small>AVAILABLE</small><strong>${summary.available||0}</strong></span><span class="busy"><small>BUSY</small><strong>${summary.busy||0}</strong></span><span class="offline"><small>OFFLINE</small><strong>${summary.offline||0}</strong></span><span class="alert"><small>ALERTS</small><strong>${summary.activeAlerts||0}</strong></span></div><div class="fleet-grid">${fleet.agents.length?fleet.agents.map(agent=>{const telemetry=agent.telemetry||{},identity=agent.identity||{},memory=telemetry.gpuMemoryTotalMiB?Math.round(telemetry.gpuMemoryUsedMiB/telemetry.gpuMemoryTotalMiB*100):null;return `<article class="fleet-agent ${agent.health.toLowerCase()}"><header><div><span>${escapeHtml(agent.site)}</span><strong>${escapeHtml(agent.agentId)}</strong></div><b>${escapeHtml(agent.health)}</b></header><div class="fleet-agent-meta"><span>AGENT<strong>v${escapeHtml(agent.version)}</strong></span><span>KIT<strong>${escapeHtml(agent.kitVersion)}</strong></span><span>LOAD<strong>${agent.runningJobs}/${agent.maxConcurrent}</strong></span></div><div class="fleet-gpu"><span>GPU ${telemetry.gpuUtilizationPercent??"—"}%</span><i style="width:${telemetry.gpuUtilizationPercent||0}%"></i><small>${escapeHtml(telemetry.gpuName||"GPU telemetry unavailable")}${memory===null?"":` · VRAM ${memory}%`}</small></div><footer><span>${escapeHtml(agent.mode)}</span><span>${agent.heartbeatAgeSeconds}s AGO</span><span>${agent.versionCompatible?"VERSION OK":"UPDATE REQUIRED"}</span><span class="identity ${identity.state==="REVOKED"?"revoked":""}">${identity.method?`${escapeHtml(identity.method)} · ${escapeHtml(identity.state)}`:"IDENTITY UNBOUND"}</span></footer></article>`;}).join(""):'<div class="connectivity-empty">尚無 Agent 心跳；請啟動受控 RTX／Omniverse Agent</div>'}</div><div class="fleet-alerts"><div><span>OFFLINE ALERTS</span><strong>${alerts.length?`${alerts.length} 個未解除告警`:"目前沒有離線告警"}</strong></div>${alerts.slice(0,5).map(alert=>`<article><b>HIGH</b><div><strong>${escapeHtml(alert.agentId)}</strong><small>${escapeHtml(alert.site)} · ${new Date(alert.detectedAt).toLocaleString("zh-TW")}</small></div>${alert.status==="ACKNOWLEDGED"?'<i>ACKNOWLEDGED</i>':`<button data-fleet-alert-ack="${alert.id}">確認告警</button>`}</article>`).join("")}</div><div class="fleet-policy">Heartbeat ${fleet.offlineAfterSeconds}s 逾時判定離線 · 最低 Agent v${escapeHtml(fleet.minimumVersion)} · 重派只選擇具 connection-probe、有效 Workload Identity、版本相容且有容量的主機</div>`;root.querySelectorAll("[data-fleet-alert-ack]").forEach(button=>button.addEventListener("click",()=>acknowledgeFleetAlert(button.dataset.fleetAlertAck)));const unread=alerts.filter(item=>item.status!=="ACKNOWLEDGED").length;if(unread>state.fleetAlertSeen){toast(`Agent Fleet 發現 ${unread} 個離線告警`);state.fleetAlertSeen=unread;}}
function fleetMaintenanceActions(agent){const stateName=agent.schedulingState||"ACTIVE",identity=agent.identity||{};if(stateName==="ACTIVE")return agent.health!=="OFFLINE"&&identity.state!=="REVOKED"?`<button data-fleet-maintenance="cordon" data-agent-id="${agent.agentId}">Cordon 維護</button>`:"";if(stateName==="CORDONED")return `<button data-fleet-maintenance="drain-wait" data-agent-id="${agent.agentId}">等待完成</button><button class="accent" data-fleet-maintenance="drain-transfer" data-agent-id="${agent.agentId}">安全轉移</button><button data-fleet-maintenance="uncordon" data-agent-id="${agent.agentId}">取消 Cordon</button>`;if(stateName==="DRAINING")return `<button class="accent" data-fleet-maintenance="drain-transfer" data-agent-id="${agent.agentId}">繼續安全轉移</button>`;return `<button class="accent" data-fleet-maintenance="uncordon" data-agent-id="${agent.agentId}">完成維護並恢復</button>`;}
function renderAgentFleet(){const root=$("#agent-fleet"),demoButton=$("#seed-demo-fleet");if(demoButton)demoButton.hidden=!state.fleetDemoAvailable;if(!state.agentFleet){root.innerHTML='<div class="connectivity-empty">管理者登入後載入 Agent Fleet Health</div>';return;}const fleet=state.agentFleet,summary=fleet.summary||{},alerts=fleet.alerts||[];root.innerHTML=`<div class="fleet-summary"><span><small>TOTAL</small><strong>${summary.total||0}</strong></span><span class="online"><small>ONLINE</small><strong>${summary.online||0}</strong></span><span><small>AVAILABLE</small><strong>${summary.available||0}</strong></span><span class="busy"><small>BUSY</small><strong>${summary.busy||0}</strong></span><span class="offline"><small>OFFLINE</small><strong>${summary.offline||0}</strong></span><span class="alert"><small>ALERTS</small><strong>${summary.activeAlerts||0}</strong></span></div><div class="fleet-maintenance-summary"><span><small>SCHEDULABLE</small><strong>${summary.schedulable||0}</strong></span><span><small>CORDONED</small><strong>${summary.cordoned||0}</strong></span><span><small>DRAINING</small><strong>${summary.draining||0}</strong></span><span><small>MAINTENANCE</small><strong>${summary.maintenance||0}</strong></span></div><div class="fleet-grid">${fleet.agents.length?fleet.agents.map(agent=>{const telemetry=agent.telemetry||{},identity=agent.identity||{},maintenance=agent.maintenance||{},scheduling=agent.schedulingState||"ACTIVE",memory=telemetry.gpuMemoryTotalMiB?Math.round(telemetry.gpuMemoryUsedMiB/telemetry.gpuMemoryTotalMiB*100):null;return `<article class="fleet-agent ${agent.health.toLowerCase()} scheduling-${scheduling.toLowerCase()}"><header><div><span>${escapeHtml(agent.site)}</span><strong>${escapeHtml(agent.agentId)}</strong></div><b>${escapeHtml(agent.health)}</b></header><div class="fleet-scheduling"><span>${escapeHtml(scheduling)}</span><small>${scheduling==="ACTIVE"?"接受新工作":scheduling==="CORDONED"?"新派工已停止":scheduling==="DRAINING"?`等待 ${agent.runningJobs} 個工作清空`:"可進行主機維護"}</small></div><div class="fleet-agent-meta"><span>AGENT<strong>v${escapeHtml(agent.version)}</strong></span><span>KIT<strong>${escapeHtml(agent.kitVersion)}</strong></span><span>LOAD<strong>${agent.runningJobs}/${agent.maxConcurrent}</strong></span></div><div class="fleet-gpu"><span>GPU ${telemetry.gpuUtilizationPercent??"—"}%</span><i style="width:${telemetry.gpuUtilizationPercent||0}%"></i><small>${escapeHtml(telemetry.gpuName||"GPU telemetry unavailable")}${memory===null?"":` · VRAM ${memory}%`}</small></div>${scheduling!=="ACTIVE"?`<div class="maintenance-progress"><span>POLICY <strong>${escapeHtml(maintenance.drainPolicy||"NOT STARTED")}</strong></span><span>PENDING <strong>${maintenance.pendingJobs??agent.runningJobs}</strong></span><span>MOVED <strong>${maintenance.transferredJobs?.length||0}</strong></span><small>${escapeHtml(maintenance.reason||"Scheduled maintenance")}</small></div>`:""}<footer><span>${escapeHtml(agent.mode)}</span><span>${agent.heartbeatAgeSeconds}s AGO</span><span>${agent.versionCompatible?"VERSION OK":"UPDATE REQUIRED"}</span><span class="identity ${identity.state==="REVOKED"?"revoked":""}">${identity.method?`${escapeHtml(identity.method)} · ${escapeHtml(identity.state)}`:"IDENTITY UNBOUND"}</span></footer><div class="fleet-maintenance-actions">${fleetMaintenanceActions(agent)}</div></article>`;}).join(""):'<div class="connectivity-empty">尚無 Agent 心跳；請啟動受控 RTX／Omniverse Agent</div>'}</div><div class="fleet-alerts"><div><span>OFFLINE ALERTS</span><strong>${alerts.length?`${alerts.length} 個未解除告警`:"目前沒有離線告警"}</strong></div>${alerts.slice(0,5).map(alert=>`<article><b>HIGH</b><div><strong>${escapeHtml(alert.agentId)}</strong><small>${escapeHtml(alert.site)} · ${new Date(alert.detectedAt).toLocaleString("zh-TW")}</small></div>${alert.status==="ACKNOWLEDGED"?'<i>ACKNOWLEDGED</i>':`<button data-fleet-alert-ack="${alert.id}">確認告警</button>`}</article>`).join("")}</div><div class="fleet-policy">Cordon 立即停止新派工 · Drain 可等待完成或轉移至相同模式、有效 Workload Identity、版本相容且有容量的 Agent · 工作歸零後自動進入 Maintenance</div>`;root.querySelectorAll("[data-fleet-alert-ack]").forEach(button=>button.addEventListener("click",()=>acknowledgeFleetAlert(button.dataset.fleetAlertAck)));root.querySelectorAll("[data-fleet-maintenance]").forEach(button=>button.addEventListener("click",()=>handleFleetMaintenance(button)));const unread=alerts.filter(item=>item.status!=="ACKNOWLEDGED").length;if(unread>state.fleetAlertSeen){toast(`Agent Fleet 發現 ${unread} 個離線告警`);state.fleetAlertSeen=unread;}}
async function handleFleetMaintenance(button){const action=button.dataset.fleetMaintenance,agentId=button.dataset.agentId,original=button.textContent;button.disabled=true;button.textContent="處理中…";try{let endpoint=action,payload={};if(action==="cordon")payload={reason:"Scheduled RTX / Omniverse maintenance"};if(action.startsWith("drain-")){endpoint="drain";payload={policy:action==="drain-transfer"?"SAFE_TRANSFER":"WAIT"};}const result=await postJson(`/api/deployment/agent/fleet/${encodeURIComponent(agentId)}/${endpoint}`,payload);if(endpoint==="cordon")toast(`${agentId} 已 Cordon，不再接受新工作`);else if(endpoint==="uncordon")toast(`${agentId} 已恢復派工`);else if(result.blocked?.length)toast(`Drain 持續中：${result.blocked.length} 個工作等待相容容量`);else if(result.transfers?.length)toast(`已安全轉移 ${result.transfers.length} 個工作，Agent 進入維護`);else toast(result.agent.schedulingState==="MAINTENANCE"?"Agent 已清空並進入維護":"Drain 已啟動，等待既有工作完成");await Promise.all([loadAgentFleet(),loadAgentJobs()]);}catch(error){toast(`Agent 維護操作失敗：${error.message}`);}finally{button.disabled=state.role!=="management";button.textContent=original;}}
function renderAgentJobs(){const button=$("#run-demo-agent");if(button)button.hidden=!state.agentDemoAvailable;if(!state.connectionJobs.length){$("#agent-job-list").innerHTML='<div class="connectivity-empty">尚無受控主機驗證工作</div>';return;}$("#agent-job-list").innerHTML=state.connectionJobs.slice(0,8).map(job=>{const owner=fleetAgent(job.agentId),reassignable=job.status==="RUNNING"&&owner?.health==="OFFLINE";return `<article class="agent-job ${job.status.toLowerCase()}"><header><span>${escapeHtml(job.status)}</span><strong>${escapeHtml(job.id)}</strong><time>${new Date(job.requestedAt).toLocaleString("zh-TW")}</time></header><div><code>${escapeHtml(job.targets.provider)} · ${escapeHtml(job.targets.nucleusHost)} · ${escapeHtml(job.targets.siem)}</code><small>CONFIG ${escapeHtml(job.configSha256.slice(0,12))}${job.demoOnly?" · DEMO ONLY":""}</small></div>${job.receipt?`<div class="agent-receipt"><b>${escapeHtml(job.receipt.mode)}</b><span>TTL ${job.receipt.credentialTtlSeconds}s</span><span>SIG ${escapeHtml(job.receipt.signature.slice(0,12))}</span>${job.receipt.checks.map(item=>`<i class="${item.status.toLowerCase()}">${escapeHtml(item.id)} ${escapeHtml(item.status)}</i>`).join("")}</div>`:`<div class="agent-dispatch"><span>AGENT ${escapeHtml(job.agentId||"UNASSIGNED")}${job.dispatchPending?" · DISPATCH PENDING":""}</span><small>${job.reassignments?.length?`已安全重派 ${job.reassignments.length} 次`:"工作租約 5 分鐘"}</small>${reassignable?`<button data-reassign-job="${job.id}">安全重派</button>`:""}</div>`}</article>`;}).join("");$("#agent-job-list").querySelectorAll("[data-reassign-job]").forEach(button=>button.addEventListener("click",()=>reassignAgentJob(button.dataset.reassignJob)));}
async function createAgentJob(demo=false){const button=$(demo?"#run-demo-agent":"#queue-agent-job"),original=button.textContent;button.disabled=true;button.textContent=demo?"執行中…":"建立中…";try{const created=await postJson("/api/deployment/agent/jobs",configPayload());if(demo)await postJson(`/api/deployment/agent/jobs/${created.job.id}/demo`,{});toast(demo?"已產生明確標示的 Demo 簽章回執":"正式 Agent 工作已排入佇列");await loadAgentJobs();loadEnterpriseStatus();}catch(error){toast(`Agent 工作建立失敗：${error.message}`);}finally{button.disabled=state.role!=="management";button.textContent=original;}}
async function seedDemoFleet(){const button=$("#seed-demo-fleet"),original=button.textContent;button.disabled=true;button.textContent="建立中…";try{await postJson("/api/deployment/agent/fleet/demo",configPayload());toast("已建立三台 Demo Agent、獨立 Workload Identity 與一個離線工作");await Promise.all([loadAgentFleet(),loadAgentJobs(),loadWorkloadIdentities()]);}catch(error){toast(`Fleet Demo 建立失敗：${error.message}`);}finally{button.disabled=state.role!=="management";button.textContent=original;}}
async function acknowledgeFleetAlert(id){try{await postJson(`/api/deployment/agent/fleet/alerts/${id}/acknowledge`,{});toast("離線告警已確認；Agent 恢復心跳後才會解除");loadAgentFleet();}catch(error){toast(`Fleet 告警確認失敗：${error.message}`);}}
async function reassignAgentJob(id){try{const result=await postJson(`/api/deployment/agent/jobs/${id}/reassign`,{});toast(`工作已安全重派至 ${result.targetAgent.agentId}`);await Promise.all([loadAgentFleet(),loadAgentJobs()]);}catch(error){toast(`工作重派被阻擋：${error.message}`);}}
async function loadEnvironmentProfiles(){if(state.role!=="management"){state.environmentProfiles=[];renderEnvironmentProfiles();return;}try{const left=$("#environment-compare-left").value,right=$("#environment-compare-right").value,response=await fetch(`/api/deployment/environments?left=${encodeURIComponent(left)}&right=${encodeURIComponent(right)}`,{cache:"no-store"}),result=await response.json();if(!response.ok)throw new Error(result.error);state.environmentProfiles=result.profiles||[];state.environmentComparison=result.comparison;state.environmentRules=result.rules||[];renderEnvironmentProfiles();}catch(error){$("#environment-profiles").innerHTML=`<div class="connectivity-empty danger">環境 Profile 離線：${escapeHtml(error.message)}</div>`;}}
function renderEnvironmentProfiles(){const labels={DEVELOPMENT:"Development",STAGING:"Staging",PRODUCTION:"Production"};if(!state.environmentProfiles.length){$("#environment-profiles").innerHTML='<div class="connectivity-empty">管理者登入後載入環境 Profile</div>';$("#environment-diff").innerHTML='<div class="connectivity-empty">尚未載入環境比較</div>';return;}$("#environment-profiles").innerHTML=state.environmentProfiles.map(profile=>`<article class="environment-profile ${profile.status.toLowerCase()}"><header><div><span>${escapeHtml(profile.environment)}</span><strong>${labels[profile.environment]}</strong></div><b>${escapeHtml(profile.status)}</b></header><div class="environment-meta"><span>REV <strong>${profile.revision}</strong></span><span>LIFECYCLE <strong>${escapeHtml(profile.lifecycle)}</strong></span><span>DRIFT <strong>${profile.driftCount}</strong></span></div><code>${profile.desiredSha256?`DESIRED ${escapeHtml(profile.desiredSha256.slice(0,14))}`:"DESIRED NOT SET"}</code><small>${profile.observed?`${escapeHtml(profile.observed.mode)} · ${escapeHtml(profile.observed.jobId)} · ${escapeHtml(profile.observed.configSha256.slice(0,12))}`:"尚無 Agent Observed Snapshot"}</small>${profile.driftCount?`<div class="profile-drift">${profile.drift.slice(0,3).map(item=>`<i>${escapeHtml(item.label)}</i>`).join("")}</div>`:""}<div class="environment-actions">${profile.environment==="DEVELOPMENT"?'<button data-environment-action="save-development">儲存目前設定</button>':""}${profile.desired?`<button data-environment-action="observe" data-environment="${profile.environment}">擷取 Agent 觀測</button>`:""}${profile.environment==="DEVELOPMENT"?'<button data-environment-action="promote" data-source="DEVELOPMENT" data-target="STAGING" class="accent-action">升級至 Staging</button>':profile.environment==="STAGING"?'<button data-environment-action="promote" data-source="STAGING" data-target="PRODUCTION" class="accent-action">升級至 Production</button>':""}</div></article>`).join("");renderEnvironmentDiff();$("#environment-rules").innerHTML=state.environmentRules.map((rule,index)=>`<span><b>${index+1}</b>${escapeHtml(rule)}</span>`).join("");document.querySelectorAll("[data-environment-action]").forEach(button=>button.addEventListener("click",()=>handleEnvironmentAction(button)));}
function renderEnvironmentDiff(){const comparison=state.environmentComparison;if(!comparison){$("#environment-diff").innerHTML='<div class="connectivity-empty">尚未載入環境比較</div>';return;}if(!comparison.differences.length){$("#environment-diff").innerHTML=`<div class="environment-same">✓ ${comparison.sameDigest?"Profile Digest 完全一致":"兩個環境目前皆未設定"}</div>`;return;}$("#environment-diff").innerHTML=`<div class="environment-diff-title"><span>${escapeHtml(comparison.left)}</span><b>${comparison.differences.length} DIFFERENCES</b><span>${escapeHtml(comparison.right)}</span></div>${comparison.differences.map(item=>`<article><strong>${escapeHtml(item.label)}</strong><code>${escapeHtml(item.before)}</code><i>→</i><code>${escapeHtml(item.after)}</code><span class="${item.severity.toLowerCase()}">${item.severity}</span></article>`).join("")}`;}
async function handleEnvironmentAction(button){const action=button.dataset.environmentAction,original=button.textContent;button.disabled=true;button.textContent="處理中…";try{if(action==="save-development")await postJson("/api/deployment/environments/development/desired",configPayload());else if(action==="observe"){const profile=state.environmentProfiles.find(item=>item.environment===button.dataset.environment),job=state.connectionJobs.find(item=>["PASSED","SIMULATED"].includes(item.status)&&item.configSha256===profile.desiredSha256)||state.connectionJobs.find(item=>["PASSED","SIMULATED"].includes(item.status));await postJson(`/api/deployment/environments/${button.dataset.environment.toLowerCase()}/observe`,job?{jobId:job.id}:{});}else await postJson("/api/deployment/environments/promote",{source:button.dataset.source,target:button.dataset.target});toast(action==="promote"?"環境 Profile 已依規則升級":action==="observe"?"Agent Observed Snapshot 已擷取":"Development Profile 已更新");await Promise.all([loadEnvironmentProfiles(),loadAgentJobs()]);}catch(error){toast(`環境操作被阻擋：${error.message}`);}finally{button.disabled=state.role!=="management";button.textContent=original;}}
function renderAirportPortfolio() {
  const airport = airportById(state.activeAirport); if (!airport) return;
  $("#airport-tabs").innerHTML = state.airports.map(item => `<button class="airport-tab ${item.id===airport.id?"active":""}" data-airport="${item.id}" role="tab" aria-selected="${item.id===airport.id}"><b>${item.id}</b><span>${item.city}</span></button>`).join("");
  $("#airport-tabs").querySelectorAll("button").forEach(button => button.addEventListener("click",()=>{state.activeAirport=button.dataset.airport;renderAirportPortfolio();syncOmniverse(false);toast(`${airportById(state.activeAirport).name_zh}基準已載入`);}));
  $("#airport-code").textContent=airport.id; $("#airport-name").textContent=airport.name_zh; $("#airport-location").textContent=`${airport.name_en} · ${airport.region}`;
  $("#airport-profile").innerHTML=`<span><i>航廈</i><strong>${airport.profile.terminals}</strong></span><span><i>登機門</i><strong>${airport.profile.gates}</strong></span><span><i>跑道</i><strong>${airport.profile.runways}</strong></span>`;
  $("#airport-kpis").innerHTML=AirportCompareCore.definitions.slice(0,6).map(def=>`<div><span>${def.label}</span><strong>${formatKpi(airport.kpis[def.key],def.key)}<small>${def.unit}</small></strong></div>`).join(""); renderComparison();
}
function renderComparison() {
  const left=airportById(state.compareLeft),right=airportById(state.compareRight); if(!left||!right)return;
  $("#compare-left-name").textContent=`${left.id} · ${left.name_zh}`; $("#compare-right-name").textContent=`${right.id} · ${right.name_zh}`;
  $("#compare-table-body").innerHTML=AirportCompareCore.compare(left,right).map(row=>`<tr><td>${row.label}<small>${row.lowerBetter?"較低較佳":"較高較佳"}</small></td><td class="${row.winner==="left"?"winner":""}">${formatKpi(row.leftValue,row.key)} ${row.unit}</td><td class="${row.winner==="right"?"winner":""}">${formatKpi(row.rightValue,row.key)} ${row.unit}</td><td class="delta">${row.delta>0?"+":""}${row.delta} ${row.unit}</td></tr>`).join("");
}

function renderDynamicSimulation() {
  if (!state.airports.length) return;
  const snapshots=state.airports.map(airport=>DynamicSimCore.snapshot(airport,state.time,state.syncLoad));
  const phase=DynamicSimCore.phaseAt(state.time);
  $("#event-state").textContent=phase.type.toUpperCase(); $("#event-state").className=`event-state ${phase.type}`;
  $("#event-title").textContent=phase.label; $("#event-detail").textContent=phase.detail; $("#event-time").textContent=`T+${String(state.time).padStart(3,"0")}`;
  $("#event-timeline").innerHTML=DynamicSimCore.events.map(event=>`<button data-time="${event.time}" class="event-node ${event.time<=state.time?"passed":""} ${phase.time===event.time?"active":""}" style="left:${event.time/140*100}%"><i></i><span>T+${event.time}</span><b>${event.label}</b></button>`).join("");
  $("#event-timeline").querySelectorAll("button").forEach(button=>button.addEventListener("click",()=>{state.time=Number(button.dataset.time);slider.value=state.time;updateClock();}));
  $("#dynamic-airport-grid").innerHTML=snapshots.map(item=>`<article class="dynamic-airport-card ${item.gateConflicts?"conflict":""}"><header><strong>${item.airportId}</strong><span>${item.phase.label}</span></header><div class="dynamic-stats"><span><i>排隊</i><b>${item.queue}<small>人</small></b></span><span><i>等待</i><b>${item.wait}<small>min</small></b></span><span><i>延誤</i><b>${item.delayedFlights}<small>班</small></b></span><span><i>衝突</i><b>${item.gateConflicts}<small>件</small></b></span></div><div class="recovery-row"><span>恢復分數</span><strong>${item.recovery}</strong></div><div class="recovery-track"><i style="width:${item.recovery}%"></i></div></article>`).join("");
  $("#recommendation-list").innerHTML=DynamicSimCore.recommendations(snapshots,state.time).map(item=>`<article class="recommendation ${item.priority.toLowerCase()}"><span>${item.priority}</span><div><strong>${item.title}</strong><p>${item.detail}</p></div></article>`).join("");
  const gateConflict=snapshots.some(item=>item.gateConflicts>0); $("#gate-conflict-overlay").classList.toggle("show",gateConflict); $("#canvas-wrap").classList.toggle("conflict-active",gateConflict);
  scheduleOmniverseSync();
}

function updateOmniverseStatus(status, detail) {
  $("#omni-status-title").textContent=status; $("#omni-status-detail").textContent=detail;
  $("#omni-status-dot").className=`omni-dot ${status.includes("ERROR")?"error":status.includes("SYNCING")?"syncing":"online"}`;
}
async function syncOmniverse(manual=false) {
  if(!PermissionCore.canSync(currentRole())){if(manual)toast("目前角色沒有同步時間與旅客負載的權限");return;}
  const key=`${state.activeAirport}:${state.time}:${state.syncLoad}`;
  if(!manual&&key===state.omniLastKey)return;
  updateOmniverseStatus("OPENUSD SYNCING",`${state.activeAirport} · T+${state.time} · ${state.syncLoad}%`);
  try {
    const response=await fetch("/api/omniverse/sync",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({role:state.role,airportId:state.activeAirport,time:state.time,loadPercent:state.syncLoad})});
    const result=await response.json(); if(!response.ok||!result.ok)throw new Error(result.error||`HTTP ${response.status}`);
    state.omniLastKey=key; updateOmniverseStatus("OPENUSD LAYER SYNCED",`${result.phase.toUpperCase()} · ${new Date(result.syncedAt).toLocaleTimeString("zh-TW",{hour12:false})}`);
    $("#omni-layer").textContent=result.layer.split("/").slice(-3).join("/"); $("#nucleus-mode").textContent=result.nucleusConfigured?"NUCLEUS TARGET":"LOCAL ONLY"; $("#nucleus-mode").classList.toggle("connected",result.nucleusConfigured); if(manual)toast("OpenUSD session layer 已同步");
  } catch(error) { updateOmniverseStatus("OPENUSD BRIDGE ERROR",`${error.message} · 請以 omniverse_bridge.py 啟動`); }
}
function scheduleOmniverseSync() {
  if(!state.omniAutoSync||state.feedbackApplying||state.time%5!==0)return;
  clearTimeout(scheduleOmniverseSync.timer); scheduleOmniverseSync.timer=setTimeout(()=>syncOmniverse(false),80);
}

function ensureLoadOption(value) {
  const select=$("#sync-load"); if(!select.querySelector(`option[value="${value}"]`)){const option=document.createElement("option");option.value=value;option.textContent=`${value}%`;select.appendChild(option);} select.value=String(value);
}
async function pollOmniverseFeedback() {
  try {
    const response=await fetch(`/api/omniverse/feedback?since=${state.feedbackRevision}`,{cache:"no-store"}); const record=await response.json();
    if(!response.ok||!record.ok)throw new Error(record.error||`HTTP ${response.status}`);
    $("#feedback-connection").textContent="LISTENING";
    const action=FeedbackCore.plan(record,{airportId:state.activeAirport},state.baseData?.flights.map(item=>item.flight)||[]); if(!action)return;
    state.feedbackApplying=true; state.feedbackRevision=record.revision; state.activeAirport=action.airportId; state.time=action.time; state.syncLoad=action.loadPercent; slider.value=state.time; ensureLoadOption(state.syncLoad);
    if(action.gateChange&&state.baseData){state.whatIf.flight=action.gateChange.flight;state.whatIf.gate=action.gateChange.gate;$("#flight-select").value=action.gateChange.flight;$("#gate-select").value=action.gateChange.gate;applyWhatIf(false);}else updateClock();
    renderAirportPortfolio(); $("#feedback-title").textContent=`${record.airportId} Stage 已回寫`; $("#feedback-detail").textContent=(record.changes||[]).join(" · ")||"狀態已同步"; $("#feedback-revision").textContent=`REV ${record.revision}`; toast("已套用 Omniverse Stage 變更"); state.feedbackApplying=false;
  } catch(error) { $("#feedback-connection").textContent="BRIDGE OFFLINE"; state.feedbackApplying=false; }
}

async function loadScenario(name) {
  state.playing = false; updatePlayButton();
  document.body.classList.add("loading");
  try {
    const response = await fetch(`/results/${name}.json`, { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    state.baseData = await response.json(); state.scenario = name; state.time = 0; slider.value = 0;
    initializeWhatIf(); applyWhatIf(false); resizeCanvas(); drawScene();
    $("#last-update").textContent = `資料更新 ${new Date(state.data.timestamp).toLocaleString("zh-TW", { hour12: false })}`;
    toast(`${scenarioMeta[name].title}已載入`);
  } catch (error) {
    $("#conflict-list").innerHTML = `<div class="empty-state"><strong>資料載入失敗</strong><p>請使用 serve_demo.sh 啟動介面<br>${error.message}</p></div>`;
  } finally { document.body.classList.remove("loading"); }
}

function initializeWhatIf() {
  const flights = state.baseData.flights;
  state.whatIf = { passengerPercent: 100, counters: 4, flight: flights[0].flight, gate: flights[0].gate };
  $("#flight-select").innerHTML = flights.map(flight => `<option value="${flight.flight}">${flight.flight}</option>`).join("");
  $("#flight-select").value = state.whatIf.flight;
  $("#gate-select").value = state.whatIf.gate;
  $("#passenger-volume").value = 100; $("#counter-count").value = 4;
  updateWhatIfLabels();
}

function updateWhatIfLabels() {
  $("#passenger-volume-output").textContent = `${state.whatIf.passengerPercent}%`;
  $("#counter-count-output").textContent = state.whatIf.counters;
}

function applyWhatIf(showToast = true) {
  if (!state.baseData) return;
  state.data = WhatIfCore.calculate(state.baseData, state.whatIf, state.scenario);
  renderDashboard(); renderWhatIfImpact();
  if (showToast) toast("What-if結果已更新");
}

function renderWhatIfImpact() {
  const metrics = state.data.metrics;
  $("#impact-queue").textContent = metrics.checkin_queue;
  $("#impact-wait").textContent = metrics.average_wait_minutes;
  $("#impact-walk").textContent = metrics.average_walk_minutes;
  $("#impact-risk").textContent = metrics.miss_risk_count;
  $("#impact-staff").textContent = metrics.ground_staff_needed;
  $("#impact-gate-conflicts").textContent = metrics.gate_conflict_count;
  [["#impact-queue",40],["#impact-wait",12],["#impact-risk",20],["#impact-gate-conflicts",0]].forEach(([selector, limit]) => {
    $(selector).classList.toggle("warning", Number($(selector).textContent) > limit);
  });
}

function renderDashboard() {
  const data = state.data; if (!data) return;
  const meta = scenarioMeta[state.scenario];
  document.querySelectorAll(".scenario-tab").forEach(button => {
    const active = button.dataset.scenario === state.scenario;
    button.classList.toggle("active", active); button.setAttribute("aria-selected", active);
  });
  $("#scenario-health").textContent = data.status;
  $("#scenario-health").className = `health-badge ${data.status.toLowerCase()}`;
  $("#scene-status").textContent = meta.tag;
  $("#scene-status").className = `status-pill ${data.status === "PASS" ? "" : "review"}`;
  $("#metric-flights").textContent = data.metrics.flight_count;
  $("#metric-conflicts").textContent = data.metrics.conflict_count;
  $("#metric-turnaround").textContent = `${data.metrics.average_turnaround_min}m`;
  $("#turnaround-progress").style.width = `${Math.min(100, data.metrics.average_turnaround_min / 70 * 100)}%`;
  $("#turnaround-progress").style.background = data.metrics.average_turnaround_min <= 55 ? "var(--cyan)" : "var(--amber)";
  $("#scenario-title").textContent = meta.title;
  $("#scenario-description").textContent = data.description;
  $("#layer-name").textContent = meta.layer;
    renderConflicts(); renderPassengerGuidance(); renderFlightTable(); updateClock();
}

function renderConflicts() {
  const conflicts = state.data.conflicts; $("#conflict-count").textContent = conflicts.length;
  if (!conflicts.length) {
    $("#conflict-list").innerHTML = `<div class="empty-state"><div class="check">✓</div><strong>未偵測到營運衝突</strong><p>登機門與滑行間隔均符合Demo規則</p></div>`; return;
  }
  $("#conflict-list").innerHTML = conflicts.map((item, index) => {
    if (item.type === "taxiway_separation") return `<div class="conflict-item"><strong>事件 ${pad(index + 1)} · 滑行間隔不足</strong><p>${item.flights.join(" ↔ ")} · ${item.movements.join(" / ")} · T+${item.intervals[0][0]}–${item.intervals[0][1]} min</p></div>`;
    if (["gate_overlap", "what_if_gate_conflict"].includes(item.type)) return `<div class="conflict-item"><strong>事件 ${pad(index + 1)} · 登機門重疊</strong><p>${item.gate} · ${item.flights.join(" / ")}</p></div>`;
    return `<div class="conflict-item"><strong>事件 ${pad(index + 1)} · 登機門關閉</strong><p>${item.gate} · ${item.flight}</p></div>`;
  }).join("");
}

function flightPhase(flight) {
  const t = state.time;
  if (t < flight.taxi_in_start) return ["待命", ""];
  if (t <= flight.taxi_in_end) return ["進場滑行", "active"];
  if (t < flight.taxi_out_start) return ["登機門作業", "active"];
  if (t <= flight.taxi_out_end) return ["推出滑行", "active"];
  return ["已離場", ""];
}

function renderFlightTable() {
  $("#flight-table").innerHTML = state.data.flights.map((flight, index) => {
    const turnaround = state.data.turnarounds[index]; const phase = flightPhase(flight);
    return `<tr><td>${flight.flight}</td><td>${flight.type}</td><td><span class="gate-chip">${flight.gate}</span></td><td>T+${flight.arrival}</td><td>T+${flight.departure}</td><td>${turnaround.minutes} min</td><td><span class="flight-state ${phase[1]}">${phase[0]}</span></td></tr>`;
  }).join("");
}

function passengerPhase(item) {
  const t = state.time;
  if (t < item.boarding_open - item.walk_minutes - 18) return ["報到中", "checkin"];
  if (t < item.boarding_open - item.walk_minutes) return ["前往安檢", "walking"];
  if (t < item.boarding_open) return ["前往登機門", "walking"];
  if (t <= item.boarding_close) return ["登機中", "boarding"];
  return ["登機截止", "closed"];
}

function renderPassengerGuidance() {
  const data = state.data;
  const metrics = data.metrics;
  $("#passenger-total").textContent = metrics.passenger_count.toLocaleString("zh-TW");
  $("#checked-in-count").textContent = metrics.checked_in_count.toLocaleString("zh-TW");
  $("#queue-count").textContent = metrics.checkin_queue;
  $("#miss-risk-count").textContent = metrics.miss_risk_count;
  const warning = metrics.checkin_queue > 40 || metrics.miss_risk_count > 20;
  $("#flow-health").textContent = warning ? "ATTENTION" : "NORMAL";
  $("#flow-health").className = `health-badge ${warning ? "review" : "pass"}`;
  $(".flow-note .pulse").classList.toggle("warning", warning);
  $("#flow-message").textContent = warning
    ? `目前報到排隊 ${metrics.checkin_queue} 人、${metrics.miss_risk_count} 人有誤機風險；建議增開櫃檯並啟動快速通道。`
    : `報到與步行動線正常；目前 ${metrics.checkin_queue} 人排隊，預估 ${metrics.miss_risk_count} 人需要地勤主動提醒。`;
  $("#guidance-cards").innerHTML = data.passenger_operations.map(item => {
    const phase = passengerPhase(item);
    return `<article class="guidance-card ${item.miss_risk >= 10 ? "risk" : ""}">
      <div class="guidance-flight"><strong>${item.flight}</strong><span>${phase[0]}</span></div>
      <div class="guidance-route"><b>${item.checkin_zone}</b><i></i><b>${item.gate}</b></div>
      <div class="checkin-progress"><span>報到完成</span><strong>${item.checkin_percent}%</strong></div>
      <div class="progress-track"><i style="width:${item.checkin_percent}%"></i></div>
      <div class="guidance-stats">
        <div><span>排隊</span><strong>${item.queue}</strong></div>
        <div><span>等待/步行</span><strong>${item.average_wait_minutes}/${item.walk_minutes}m</strong></div>
        <div><span>風險</span><strong class="risk-value">${item.miss_risk}</strong></div>
      </div>
    </article>`;
  }).join("");
}

function updateClock() {
  const display = formatTime(state.time);
  $("#time-output").textContent = display; $("#board-clock").textContent = display;
  $("#scene-time").textContent = `T+${String(state.time).padStart(3, "0")} MIN`;
  renderFlightTable(); renderPassengerGuidance(); renderDynamicSimulation(); drawScene();
}

function resizeCanvas() {
  const rect = canvas.getBoundingClientRect(); const scale = window.devicePixelRatio || 1;
  canvas.width = Math.floor(rect.width * scale); canvas.height = Math.floor(rect.height * scale);
  ctx.setTransform(scale, 0, 0, scale, 0, 0); drawScene();
}

function project(x, y, z = 0) {
  const rect = canvas.getBoundingClientRect(); const s = Math.min(rect.width / 580, rect.height / 390) * state.zoom;
  return { x: rect.width * .5 + (x - y * .42) * s + state.panX, y: rect.height * .71 + (x * .16 + y * .36 - z) * s + state.panY, s };
}

function polygon(points, fill, stroke = null, width = 1) {
  ctx.beginPath(); points.forEach((point, i) => i ? ctx.lineTo(point.x, point.y) : ctx.moveTo(point.x, point.y)); ctx.closePath();
  ctx.fillStyle = fill; ctx.fill(); if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = width; ctx.stroke(); }
}

function box(x, y, z, w, d, h, colors) {
  const p = [project(x-w/2,y-d/2,z), project(x+w/2,y-d/2,z), project(x+w/2,y+d/2,z), project(x-w/2,y+d/2,z)];
  const top = p.map(v => ({x:v.x,y:v.y-h*v.s}));
  polygon([p[1],p[2],top[2],top[1]], colors[1]); polygon([p[2],p[3],top[3],top[2]], colors[2]); polygon(top, colors[0], "#ffffff15");
}

function line3d(a, b, color, width = 2, dash = []) {
  const pa = project(...a), pb = project(...b); ctx.beginPath(); ctx.moveTo(pa.x, pa.y); ctx.lineTo(pb.x, pb.y); ctx.strokeStyle = color; ctx.lineWidth = width; ctx.setLineDash(dash); ctx.stroke(); ctx.setLineDash([]);
}

function drawAircraft(flight, gateIndex) {
  const gatePositions = {A1:-90, A2:-30, A3:30, A4:90}; let x = gatePositions[flight.gate] ?? 0, y = 20, heading = 0;
  const t = state.time;
  if (t < flight.taxi_in_start) { x = -220 + gateIndex*28; y = -200; heading = Math.PI/2; }
  else if (t <= flight.taxi_in_end) { const q=(t-flight.taxi_in_start)/(flight.taxi_in_end-flight.taxi_in_start); x=(-220+(220+x)*q); y=-95+(115*q); heading = q < .72 ? 0 : -Math.PI/2; }
  else if (t < flight.taxi_out_start) { y = 20; heading = -Math.PI/2; }
  else if (t <= flight.taxi_out_end) { const q=(t-flight.taxi_out_start)/(flight.taxi_out_end-flight.taxi_out_start); x=x+(220-x)*q; y=20-115*q; heading = q < .28 ? Math.PI/2 : 0; }
  else { x = 250; y = -200; heading = 0; }
  const p=project(x,y,4), scale=clamp(p.s*.55,.45,1.25); ctx.save(); ctx.translate(p.x,p.y-5*p.s); ctx.rotate(heading); ctx.scale(scale,scale);
  const alert = state.data.conflicts.some(c => c.flights?.includes(flight.flight));
  ctx.fillStyle = alert ? "#ff7a72" : "#e7f2f8"; ctx.strokeStyle = alert ? "#ffb3ad" : "#83b9d3"; ctx.lineWidth=1.2;
  ctx.beginPath(); ctx.moveTo(24,0); ctx.quadraticCurveTo(10,-5,-17,-4); ctx.lineTo(-28,-13); ctx.lineTo(-34,-12); ctx.lineTo(-26,-2); ctx.lineTo(-14,0); ctx.lineTo(-26,2); ctx.lineTo(-34,12); ctx.lineTo(-28,13); ctx.lineTo(-17,4); ctx.quadraticCurveTo(10,5,24,0); ctx.fill(); ctx.stroke(); ctx.restore();
  if(state.labels){ctx.fillStyle="#d8e8f2";ctx.font="700 10px ui-monospace,monospace";ctx.fillText(flight.flight,p.x-18,p.y-18);}
}

function drawPassengers() {
  if (!state.data?.passenger_operations) return;
  const gateXs = {A1:-90, A2:-30, A3:30, A4:90};
  const colors = ["#5be3a2", "#50d4e6", "#9b8cff", "#f5bd45"];
  state.data.passenger_operations.forEach((item, flightIndex) => {
    const gateX = gateXs[item.gate] ?? 0;
    const phase = passengerPhase(item)[1];
    const progressBase = phase === "checkin" ? .08 : phase === "walking" ? .58 : phase === "boarding" ? .9 : 1;
    const visibleCount = Math.min(12, Math.max(5, Math.round(item.passengers / 18)));
    const startX = -112 + flightIndex * 18;
    for (let i=0; i<visibleCount; i++) {
      const wave = ((state.time * .012) + i / visibleCount + flightIndex * .13) % 1;
      let progress = clamp(progressBase + (wave - .5) * .26, 0, 1);
      if (phase === "checkin") progress *= .28;
      if (phase === "closed") progress = 1;
      const x = startX + (gateX - startX) * progress;
      const y = 96 - 49 * progress + Math.sin(i * 2.1 + state.time * .12) * 2;
      const p = project(x, y, 3);
      ctx.fillStyle = item.miss_risk >= 10 && i < 3 ? "#ff746f" : colors[flightIndex];
      ctx.beginPath(); ctx.arc(p.x, p.y - 3*p.s, clamp(1.7*p.s, 1.5, 3.2), 0, Math.PI*2); ctx.fill();
    }
    line3d([startX,96,.7],[gateX,47,.7], item.miss_risk >= 10 ? "#9a6641" : "#2d7d7e", 1.2, [5,5]);
  });
}

function drawScene() {
  if (!state.data || !canvas.width) return;
  const rect=canvas.getBoundingClientRect(); ctx.clearRect(0,0,rect.width,rect.height);
  const gradient=ctx.createLinearGradient(0,0,0,rect.height); gradient.addColorStop(0,"#071522");gradient.addColorStop(1,"#050c13");ctx.fillStyle=gradient;ctx.fillRect(0,0,rect.width,rect.height);
  ctx.strokeStyle="#17304455";ctx.lineWidth=1;
  for(let i=-420;i<=420;i+=30) line3d([i,-270,0],[i,120,0],"#17304455",1);
  for(let i=-270;i<=120;i+=30) line3d([-420,i,0],[420,i,0],"#17304455",1);
  box(0,-260,0,850,44,.4,["#1b252e","#111820","#0d151c"]); line3d([-400,-260,.6],[400,-260,.6],"#d5a63c",2,[14,14]);
  box(0,-95,0,600,24,.3,["#263440","#18222b","#131c23"]); line3d([-290,-95,.5],[290,-95,.5],"#f1c247",2,[12,10]);
  box(0,82,0,265,48,24,["#315f79","#193c52","#132f43"]);
  box(-78,104,0,48,8,4,["#396879","#214657","#173541"]);
  box(-22,104,0,48,8,4,["#396879","#214657","#173541"]);
  if(state.labels){const c1=project(-78,104,8),c2=project(-22,104,8);ctx.fillStyle="#9bdcea";ctx.font="800 9px ui-monospace,monospace";ctx.fillText("CHECK-IN C",c1.x-25,c1.y);ctx.fillText("CHECK-IN D",c2.x-25,c2.y);}
  [-90,-30,30,90].forEach((x,i)=>{ box(x,39,0,38,48,.35,["#163548","#102531","#0c1c26"]); line3d([x,15,.5],[x,-95,.5],"#6b6337",2); if(state.labels){const p=project(x,56,14);ctx.fillStyle="#8fd9ed";ctx.font="800 11px ui-monospace,monospace";ctx.fillText(`A${i+1}`,p.x-7,p.y);}});
  if(state.time>=55&&state.time<85){[-30,30].forEach(x=>{const p=project(x,39,6),radius=10+Math.sin(Date.now()/120)*4;ctx.strokeStyle="#ff5c66";ctx.lineWidth=3;ctx.beginPath();ctx.arc(p.x,p.y,radius,0,Math.PI*2);ctx.stroke();});}
  [[-105,58,"#e0a541"],[-45,58,"#e0a541"],[45,58,"#4dc58b"],[105,58,"#df6158"]].forEach(v=>box(v[0],v[1],1,8,4,2,[v[2],v[2],v[2]]));
  drawPassengers();
  state.data.flights.forEach((flight,index)=>drawAircraft(flight,index));
  if(state.data.conflicts.length){const p=project(0,-95,3);ctx.fillStyle="#ff5c66";ctx.beginPath();ctx.arc(p.x,p.y,6+Math.sin(Date.now()/180)*2,0,Math.PI*2);ctx.fill();}
}

function updatePlayButton(){ $("#play-button .action-label").textContent=state.playing?"暫停模擬":"播放模擬";$("#play-button .play-icon").textContent=state.playing?"Ⅱ":"▶"; }
function animate(){ if(!state.playing)return; state.time=state.time>=140?0:state.time+1;slider.value=state.time;updateClock();state.animation=setTimeout(()=>requestAnimationFrame(animate),140); }

document.querySelectorAll(".scenario-tab").forEach(button=>button.addEventListener("click",()=>loadScenario(button.dataset.scenario)));
$("#passenger-volume").addEventListener("input", event => { state.whatIf.passengerPercent = Number(event.target.value); updateWhatIfLabels(); applyWhatIf(false); });
$("#counter-count").addEventListener("input", event => { state.whatIf.counters = Number(event.target.value); updateWhatIfLabels(); applyWhatIf(false); });
$("#flight-select").addEventListener("change", event => { state.whatIf.flight = event.target.value; const flight = state.data.flights.find(item => item.flight === state.whatIf.flight); state.whatIf.gate = flight.gate; $("#gate-select").value = flight.gate; applyWhatIf(false); });
$("#gate-select").addEventListener("change", event => { state.whatIf.gate = event.target.value; applyWhatIf(); });
$("#reset-whatif").addEventListener("click", () => { initializeWhatIf(); applyWhatIf(); });
$("#play-button").addEventListener("click",()=>{state.playing=!state.playing;updatePlayButton();if(state.playing)animate();});
slider.addEventListener("input",event=>{state.time=Number(event.target.value);updateClock();});
$("#step-back").addEventListener("click",()=>{state.time=clamp(state.time-5,0,140);slider.value=state.time;updateClock();});
$("#step-forward").addEventListener("click",()=>{state.time=clamp(state.time+5,0,140);slider.value=state.time;updateClock();});
$("#toggle-labels").addEventListener("click",event=>{state.labels=!state.labels;event.currentTarget.classList.toggle("active",state.labels);drawScene();});
$("#reset-view").addEventListener("click",()=>{state.panX=0;state.panY=0;state.zoom=1;drawScene();toast("視圖已重設");});
canvas.addEventListener("wheel",event=>{event.preventDefault();state.zoom=clamp(state.zoom*(event.deltaY>0?.92:1.08),.65,1.8);drawScene();},{passive:false});
canvas.addEventListener("pointerdown",event=>{state.drag={x:event.clientX,y:event.clientY,panX:state.panX,panY:state.panY};canvas.setPointerCapture(event.pointerId);});
canvas.addEventListener("pointermove",event=>{if(!state.drag)return;state.panX=state.drag.panX+event.clientX-state.drag.x;state.panY=state.drag.panY+event.clientY-state.drag.y;drawScene();});
canvas.addEventListener("pointerup",()=>state.drag=null);
window.addEventListener("resize",resizeCanvas);
$("#compare-left").addEventListener("change",event=>{state.compareLeft=event.target.value;renderComparison();});
$("#compare-right").addEventListener("change",event=>{state.compareRight=event.target.value;renderComparison();});
$("#sync-load").addEventListener("change",event=>{state.syncLoad=Number(event.target.value);renderDynamicSimulation();drawScene();toast(`同步負載已調整為 ${state.syncLoad}%`);});
$("#sync-omniverse").addEventListener("click",()=>syncOmniverse(true));
$("#auto-sync").addEventListener("change",event=>{state.omniAutoSync=event.target.checked;if(state.omniAutoSync)syncOmniverse(false);});
$("#login-button").addEventListener("click",()=>$("#login-dialog").showModal());
$("#logout-button").addEventListener("click",logout);
$("#cancel-login").addEventListener("click",()=>$("#login-dialog").close());
$("#login-form").addEventListener("submit",login);
$("#prepare-staging").addEventListener("click",prepareStaging);
$("#retry-notifications").addEventListener("click",retryNotifications);
$("#request-staging").addEventListener("click",()=>requestPromotion("STAGING"));
$("#request-production").addEventListener("click",()=>requestPromotion("PRODUCTION"));
$("#request-rollback").addEventListener("click",()=>requestPromotion("PRODUCTION","ROLLBACK"));
$("#sync-siem").addEventListener("click",syncSiem);
$("#config-provider").addEventListener("change",updateConfigFields);
$("#config-siem").addEventListener("change",updateConfigFields);
$("#config-generator-form").addEventListener("submit",generateConfigBundle);
$("#test-connectivity").addEventListener("click",testConnectivity);
$("#queue-agent-job").addEventListener("click",()=>createAgentJob(false));
$("#run-demo-agent").addEventListener("click",()=>createAgentJob(true));
$("#seed-demo-fleet").addEventListener("click",seedDemoFleet);
$("#maintenance-window-form").addEventListener("submit",createMaintenanceWindow);
document.querySelectorAll("[data-maintenance-export]").forEach(button=>button.addEventListener("click",()=>exportMaintenanceEvidence(button.dataset.maintenanceExport)));
$("#environment-compare-left").addEventListener("change",loadEnvironmentProfiles);
$("#environment-compare-right").addEventListener("change",loadEnvironmentProfiles);
document.querySelectorAll("[data-audit-filter]").forEach(button=>button.addEventListener("click",()=>openAclDetails(button.dataset.auditFilter)));
$("#acl-history-range").addEventListener("change",loadAclHistory);
document.querySelectorAll("[data-export-format]").forEach(button=>button.addEventListener("click",()=>exportAudit(button.dataset.exportFormat)));
$("#set-baseline").addEventListener("click",setBaseline);
$("#change-department").addEventListener("change",()=>{updateChangeAttributes();updateGovernanceAccess();});
$("#change-request-form").addEventListener("submit",submitChange);
$("#close-acl-detail").addEventListener("click",()=>$("#acl-detail-dialog").close());
$("#acl-detail-dialog").addEventListener("click",event=>{if(event.target===$("#acl-detail-dialog"))event.currentTarget.close();});
updateChangeAttributes();
initializeMaintenanceWindowDefaults();updateMaintenanceAccess();
Promise.all([loadAirports(),loadScenario("normal"),loadPermissions(),loadGovernance()]).then(()=>{loadEnterpriseStatus();pollOmniverseFeedback();pollAclAudit();setInterval(pollOmniverseFeedback,1500);setInterval(pollAclAudit,5000);setInterval(loadGovernance,5000);setInterval(()=>{if(state.role==="management")loadAgentFleet();},10000);}).catch(error=>toast(`初始化失敗：${error.message}`));

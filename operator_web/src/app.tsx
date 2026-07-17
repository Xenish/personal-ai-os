import { useEffect, useMemo, useRef, useState } from "react";
import {
	Link,
	NavLink,
	Navigate,
	Outlet,
	Route,
	Routes,
	useLocation,
	useNavigate,
	useParams,
} from "react-router-dom";

type WorkerState =
	| "pending_approval"
	| "online"
	| "busy"
	| "degraded"
	| "offline"
	| "draining"
	| "disabled"
	| "revoked";
type JobState =
	| "created"
	| "queued"
	| "assigned"
	| "running"
	| "completed"
	| "failed"
	| "interrupted"
	| "retrying"
	| "waiting_approval"
	| "cancelled";
type TrustLevel = "low" | "standard" | "high";

type HealthResponse = { status: string; checks: Record<string, string> };
type OperatorSummary = {
	workers: Record<WorkerState, number>;
	jobs: {
		created: number;
		queued: number;
		running: number;
		completed_last_24h: number;
		failed_last_24h: number;
	};
	artifacts: { count: number; total_size_bytes: number };
	recent_failures: Array<{
		job_id: string;
		job_type: string;
		error_code: string | null;
		completed_at: string;
	}>;
	generated_at: string;
};
type WorkerSummary = {
	worker_id: string;
	display_name: string;
	state: WorkerState;
	trust_level: TrustLevel;
	reported_capabilities: string[];
	approved_capabilities: string[];
	effective_capabilities: string[];
	allowed_job_types: string[];
	max_concurrent_jobs: number;
	active_attempt_count: number;
	available_execution_slots: number;
	last_heartbeat_at: string | null;
	created_at: string;
	approved_at: string | null;
	agent_version: string | null;
};
type WorkerListResponse = {
	items: WorkerSummary[];
	next_cursor: string | null;
};
type WorkerPairing = {
	pairing_id: string;
	worker_id: string | null;
	state: "pending" | "approved" | "rejected" | "expired";
	display_name_requested: string | null;
	display_name_effective: string | null;
	reported_capabilities: string[];
	approved_capabilities: string[];
	allowed_job_types: string[];
	trust_level: TrustLevel | null;
	max_concurrent_jobs: number | null;
	agent_version: string | null;
	created_at: string;
	pairing_code_expires_at: string;
	claimed_at: string | null;
	approved_at: string | null;
	rejected_at: string | null;
	credential_delivered_at: string | null;
};
type WorkerPairingListResponse = {
	items: WorkerPairing[];
	next_cursor: string | null;
};
type JobSummary = {
	job_id: string;
	job_type: string;
	state: JobState;
	priority: number;
	attempt_count: number;
	current_or_last_worker_id: string | null;
	current_or_last_worker_display_name: string | null;
	created_at: string;
	started_at: string | null;
	completed_at: string | null;
	execution_profile: string | null;
	failure_summary: { error_code?: string; error_message?: string } | null;
};
type JobListResponse = { items: JobSummary[]; next_cursor: string | null };
type JobAttempt = {
	attempt_id: string;
	attempt_number: number;
	worker_id: string | null;
	worker_display_name: string | null;
	state: string;
	lease_expires_at: string | null;
	started_at: string | null;
	finished_at: string | null;
	termination_reason: string | null;
	error_code: string | null;
	error_message: string | null;
};
type Artifact = {
	artifact_id: string;
	job_id: string;
	attempt_id: string | null;
	role: "input" | "output";
	logical_path: string;
	content_type: string;
	size_bytes: number;
	sha256: string;
	created_at: string;
};
type JobDetail = {
	job_id: string;
	job_type: string;
	state: JobState;
	priority: number;
	payload_summary: Record<string, unknown>;
	result: Record<string, unknown> | null;
	execution_profile: string | null;
	required_capabilities: string[];
	required_trust_level: TrustLevel;
	max_attempts: number;
	available_at: string;
	created_at: string;
	started_at: string | null;
	completed_at: string | null;
	artifacts: Artifact[];
	attempts: JobAttempt[];
	audit_event_ids: string[];
};
type ToolBindingSummary = {
	binding_type: string;
	job_type: string;
	execution_profile?: string | null;
};
type ToolSummary = {
	tool_id: string;
	name: string;
	description: string;
	active_version: string;
	enabled: boolean;
	risk_level: string;
	execution_location: string;
	required_worker_capabilities: string[];
	required_trust_level: TrustLevel;
	binding: ToolBindingSummary;
	created_at: string;
};
type ToolListResponse = {
	items: ToolSummary[];
	next_cursor: string | null;
};
type ToolDetail = ToolSummary & {
	input_schema: Record<string, unknown>;
	output_schema: Record<string, unknown>;
	permission_scopes: string[];
	approval_policy: string;
	timeout_seconds: number;
	resource_limits: Record<string, unknown>;
	implementation_version: string;
	provenance: Record<string, unknown>;
	deprecation_state: string;
	immutable_manifest_hash: string;
};
type ToolVersion = {
	tool_id: string;
	version: string;
	name: string;
	description: string;
	is_active: boolean;
	enabled: boolean;
	input_schema: Record<string, unknown>;
	output_schema: Record<string, unknown>;
	execution_location: string;
	required_worker_capabilities: string[];
	required_trust_level: TrustLevel;
	permission_scopes: string[];
	risk_level: string;
	approval_policy: string;
	timeout_seconds: number;
	resource_limits: Record<string, unknown>;
	implementation_version: string;
	provenance: Record<string, unknown>;
	deprecation_state: string;
	immutable_manifest_hash: string;
	binding: ToolBindingSummary;
	created_at: string;
};
type ToolVersionListResponse = {
	items: ToolVersion[];
};
type ToolActivateVersionRequest = {
	version: string;
};
type SkillKind = "instruction_only" | "executable_guidance" | "workflow";
type SkillAllowedTool = {
	tool_id: string;
	required: boolean;
};
type SkillResource = {
	logical_path: string;
	resource_kind: string;
	content_type: string;
	size_bytes: number;
	sha256: string;
	required: boolean;
	executable_indicator: boolean;
	description?: string | null;
};
type SkillSummary = {
	skill_id: string;
	name: string;
	description: string;
	skill_kind: SkillKind;
	active_version: string;
	enabled: boolean;
	imported_source_format: string;
	deprecation_state: string;
	allowed_tool_count: number;
	resource_count: number;
	created_at: string;
};
type SkillListResponse = {
	items: SkillSummary[];
	next_cursor: string | null;
};
type SkillDetail = SkillSummary & {
	instructions_text: string;
	input_schema: Record<string, unknown>;
	output_schema: Record<string, unknown>;
	required_capabilities: string[];
	permission_scopes: Record<string, unknown>;
	model_hints: Record<string, unknown>;
	examples: Array<Record<string, unknown>>;
	evaluation_criteria: Array<Record<string, unknown>>;
	compatibility_metadata: Record<string, unknown>;
	worker_environment_requirements: Record<string, unknown>;
	provenance: Record<string, unknown>;
	immutable_package_hash: string;
	format_version: string;
	allowed_tools: SkillAllowedTool[];
	resources: SkillResource[];
};
type SkillVersion = {
	skill_id: string;
	name: string;
	description: string;
	version: string;
	is_active: boolean;
	enabled: boolean;
	format_version: string;
	skill_kind: SkillKind;
	instructions_text: string;
	input_schema: Record<string, unknown>;
	output_schema: Record<string, unknown>;
	required_capabilities: string[];
	permission_scopes: Record<string, unknown>;
	model_hints: Record<string, unknown>;
	examples: Array<Record<string, unknown>>;
	evaluation_criteria: Array<Record<string, unknown>>;
	compatibility_metadata: Record<string, unknown>;
	worker_environment_requirements: Record<string, unknown>;
	provenance: Record<string, unknown>;
	imported_source_format: string;
	deprecation_state: string;
	immutable_package_hash: string;
	allowed_tools: SkillAllowedTool[];
	resources: SkillResource[];
	created_at: string;
};
type SkillVersionListResponse = {
	items: SkillVersion[];
};
type PairingCreateResponse = {
	pairing_id: string;
	pairing_code: string;
	expires_at: string;
};
type CreateJobResponse = {
	job_id: string;
	state: string;
	job_type: string;
};
type ApiError = Error & { status?: number };

const TOKEN_KEY = "personal-ai-operator-admin-token";

function createApiError(message: string, status?: number): ApiError {
	const error = new Error(message) as ApiError;
	error.status = status;
	return error;
}

function useDocumentHidden(): boolean {
	const [hidden, setHidden] = useState(document.hidden);

	useEffect(() => {
		const update = (): void => setHidden(document.hidden);
		document.addEventListener("visibilitychange", update);
		return () => document.removeEventListener("visibilitychange", update);
	}, []);

	return hidden;
}

function useSessionToken(): [string, (value: string | null) => void] {
	const [token, setTokenState] = useState<string>(
		() => sessionStorage.getItem(TOKEN_KEY) ?? "",
	);

	const setToken = (value: string | null): void => {
		if (!value) {
			sessionStorage.removeItem(TOKEN_KEY);
			setTokenState("");
			return;
		}
		sessionStorage.setItem(TOKEN_KEY, value);
		setTokenState(value);
	};

	return [token, setToken];
}

function useApi(token: string, clearToken: () => void) {
	return useMemo(() => {
		async function request<T>(
			path: string,
			init: RequestInit = {},
			requireAuth = true,
		): Promise<T> {
			const headers = new Headers(init.headers ?? {});
			if (requireAuth && token) {
				headers.set("X-Admin-Token", token);
			}
			const response = await fetch(path, { ...init, headers });
			if (response.status === 401 && requireAuth) {
				clearToken();
				throw createApiError("Admin token rejected. Sign in again.", 401);
			}
			if (!response.ok) {
				let detail = `${response.status} ${response.statusText}`;
				try {
					const body = (await response.json()) as { detail?: string };
					if (body.detail) {
						detail = body.detail;
					}
				} catch {
					// ignore parse errors
				}
				throw createApiError(detail, response.status);
			}
			if (response.status === 204) {
				return undefined as T;
			}
			return (await response.json()) as T;
		}

		async function downloadArtifact(artifact: Artifact): Promise<void> {
			const response = await fetch(
				`/api/v1/operator/artifacts/${artifact.artifact_id}/download`,
				{
					headers: { "X-Admin-Token": token },
				},
			);
			if (response.status === 401) {
				clearToken();
				throw createApiError("Admin token rejected. Sign in again.", 401);
			}
			if (!response.ok) {
				throw createApiError(
					`Artifact download failed with ${response.status}`,
					response.status,
				);
			}
			const blob = await response.blob();
			const url = URL.createObjectURL(blob);
			const anchor = document.createElement("a");
			anchor.href = url;
			anchor.download =
				artifact.logical_path.split("/").pop() ?? "artifact.bin";
			document.body.appendChild(anchor);
			anchor.click();
			anchor.remove();
			URL.revokeObjectURL(url);
		}

		return { request, downloadArtifact };
	}, [token, clearToken]);
}

function usePollingData<T>(
	loader: () => Promise<T>,
	deps: unknown[],
	options: {
		enabled?: boolean;
		intervalMs?: number;
		hiddenIntervalMs?: number;
	} = {},
) {
	const hidden = useDocumentHidden();
	const intervalMs = options.intervalMs ?? 15000;
	const hiddenIntervalMs = options.hiddenIntervalMs ?? 60000;
	const enabled = options.enabled ?? true;
	const [data, setData] = useState<T | null>(null);
	const [error, setError] = useState<string>("");
	const [loading, setLoading] = useState(true);
	const [lastUpdated, setLastUpdated] = useState<string>("");
	const loaderRef = useRef(loader);
	const hasLoadedRef = useRef(false);
	loaderRef.current = loader;

	useEffect(() => {
		if (!enabled) {
			return;
		}
		let cancelled = false;
		let timer: number | undefined;

		const run = async (): Promise<void> => {
			if (!cancelled) {
				setLoading(!hasLoadedRef.current);
			}
			try {
				const result = await loaderRef.current();
				if (cancelled) {
					return;
				}
				setData(result);
				hasLoadedRef.current = true;
				setError("");
				setLastUpdated(new Date().toISOString());
			} catch (err) {
				if (cancelled) {
					return;
				}
				setError(err instanceof Error ? err.message : "Unknown network error");
			} finally {
				if (!cancelled) {
					setLoading(false);
					timer = window.setTimeout(
						run,
						hidden ? hiddenIntervalMs : intervalMs,
					);
				}
			}
		};

		void run();
		return () => {
			cancelled = true;
			window.clearTimeout(timer);
		};
		// eslint-disable-next-line react-hooks/exhaustive-deps
	}, [enabled, hidden, intervalMs, hiddenIntervalMs, ...deps]);

	return {
		data,
		error,
		loading,
		lastUpdated,
		refreshLabel: lastUpdated ? formatDateTime(lastUpdated) : "Never",
	};
}

function useAuthedGuard(token: string): boolean {
	return token.trim().length > 0;
}

function formatDateTime(value: string | null): string {
	if (!value) {
		return "Never";
	}
	return new Date(value).toLocaleString();
}

function formatBytes(bytes: number): string {
	if (bytes < 1024) {
		return `${bytes} B`;
	}
	if (bytes < 1024 * 1024) {
		return `${(bytes / 1024).toFixed(1)} KiB`;
	}
	return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
}

function splitLines(value: string): string[] {
	return value
		.split(/\r?\n|,/)
		.map((item) => item.trim())
		.filter(Boolean);
}

function statusTone(value: string): string {
	if (["ok", "online", "completed"].includes(value)) return "online";
	if (["busy", "running"].includes(value)) return "busy";
	if (["degraded", "draining", "queued", "waiting_approval"].includes(value))
		return "degraded";
	return "error";
}

function riskTone(value: string): string {
	if (value === "low") return "online";
	if (value === "moderate") return "degraded";
	return "error";
}

function deprecationTone(value: string): string {
	if (value === "active") return "online";
	if (value === "deprecated") return "degraded";
	return "error";
}

function trustTone(value: TrustLevel): string {
	if (value === "low") return "degraded";
	if (value === "standard") return "busy";
	return "error";
}

function executionLocationLabel(value: string): string {
	if (value === "worker_job_system") {
		return "Worker job system";
	}
	if (value === "control_plane") {
		return "Control plane execution";
	}
	return value;
}

function bindingSummary(binding: ToolBindingSummary): string {
	return [
		binding.binding_type,
		binding.job_type,
		binding.execution_profile ?? null,
	]
		.filter(Boolean)
		.join(" / ");
}

function formatList(values: string[]): string {
	return values.join(", ") || "none";
}

function renderJsonText(value: unknown): string {
	return JSON.stringify(value, null, 2);
}

function skillKindTone(value: SkillKind): string {
	if (value === "instruction_only") return "online";
	if (value === "executable_guidance") return "busy";
	return "degraded";
}

function skillKindDescription(value: SkillKind): string {
	if (value === "instruction_only") {
		return "guidance only";
	}
	if (value === "executable_guidance") {
		return "may reference registered tools but has no direct execution authority";
	}
	return "declarative multi-step guidance, not a running plan";
}

function formatBoolean(value: boolean): string {
	return value ? "yes" : "no";
}

function formatUnknownScalar(value: unknown): string {
	if (typeof value === "string" && value.trim()) {
		return value;
	}
	return "none";
}

function formatUnknownStringList(value: unknown): string {
	if (!Array.isArray(value)) {
		return "none";
	}
	return formatList(
		value.filter((item): item is string => typeof item === "string"),
	);
}

function formatUnknownBoolean(value: unknown): string {
	if (typeof value !== "boolean") {
		return "none";
	}
	return value ? "required" : "not required";
}

function formatMaybeNumber(value: unknown, suffix: string): string {
	if (typeof value !== "number") {
		return "none";
	}
	return `${value} ${suffix}`;
}

function RequireAuth({ token }: { token: string }): JSX.Element {
	const location = useLocation();
	if (!useAuthedGuard(token)) {
		return <Navigate to="/login" replace state={{ from: location.pathname }} />;
	}
	return <Outlet />;
}

function Layout({
	token,
	clearToken,
}: {
	token: string;
	clearToken: () => void;
}): JSX.Element {
	return (
		<div className="app-shell">
			<aside className="sidebar">
				<h1 className="brand">
					Operator Web
					<small>Tailnet-only control plane</small>
				</h1>
				<nav className="nav-list">
					<NavLink className="nav-link" to="/dashboard">
						Dashboard
					</NavLink>
					<NavLink className="nav-link" to="/workers">
						Workers
					</NavLink>
					<NavLink className="nav-link" to="/pairings">
						Pairings
					</NavLink>
					<NavLink className="nav-link" to="/jobs">
						Jobs
					</NavLink>
					<NavLink className="nav-link" to="/tools">
						Tool Registry
					</NavLink>
					<NavLink className="nav-link" to="/skills">
						Skill Registry
					</NavLink>
				</nav>
				<div className="section-spacing stack">
					<span className="token-chip">Admin token loaded</span>
					<button className="ghost-button" onClick={clearToken} type="button">
						Sign out
					</button>
				</div>
			</aside>
			<main className="shell-main">
				<Outlet />
			</main>
		</div>
	);
}

function LoginPage({
	setToken,
}: {
	setToken: (value: string | null) => void;
}): JSX.Element {
	const [value, setValue] = useState("");
	const [error, setError] = useState("");
	const navigate = useNavigate();
	const location = useLocation();
	const from =
		(location.state as { from?: string } | null)?.from ?? "/dashboard";

	return (
		<div className="login-shell">
			<form
				className="login-panel stack"
				onSubmit={(event) => {
					event.preventDefault();
					if (!value.trim()) {
						setError("Admin token is required.");
						return;
					}
					setError("");
					setToken(value.trim());
					navigate(from, { replace: true });
				}}
			>
				<div>
					<h1>Operator Web V1</h1>
					<p className="page-subtitle">
						Uses the existing <code>X-Admin-Token</code> mechanism. The token is
						stored only in browser session scope.
					</p>
				</div>
				{error ? <div className="banner error">{error}</div> : null}
				<label className="field-label">
					Admin token
					<input
						autoComplete="off"
						className="input"
						data-testid="admin-token-input"
						onChange={(event) => setValue(event.target.value)}
						type="password"
						value={value}
					/>
				</label>
				<button className="button" type="submit">
					Sign in
				</button>
			</form>
		</div>
	);
}

function DashboardPage({
	api,
}: { api: ReturnType<typeof useApi> }): JSX.Element {
	const summary = usePollingData(async () => {
		const [live, ready, operator] = await Promise.all([
			api.request<HealthResponse>("/health", {}, false),
			api.request<HealthResponse>("/health/ready", {}, false),
			api.request<OperatorSummary>("/api/v1/operator/summary"),
		]);
		return { live, ready, operator };
	}, [api]);

	const data = summary.data;

	return (
		<section className="stack">
			<header className="page-header">
				<div>
					<h1>Dashboard</h1>
					<p className="page-subtitle">
						Live overview of health, workers, jobs, artifacts and recent
						failures.
					</p>
				</div>
				<span className="token-chip">Last refresh: {summary.refreshLabel}</span>
			</header>
			{summary.error ? (
				<div className="banner error">{summary.error}</div>
			) : null}
			{summary.loading && !data ? (
				<div className="empty-state">Loading dashboard…</div>
			) : null}
			{data ? (
				<>
					<div className="card-grid">
						<Panel title="Core live">
							<span
								className="status-chip"
								data-tone={statusTone(data.live.status)}
							>
								{data.live.status}
							</span>
						</Panel>
						<Panel title="Core ready">
							<span
								className="status-chip"
								data-tone={statusTone(data.ready.status)}
							>
								{data.ready.status}
							</span>
						</Panel>
						<Panel title="Artifacts">
							<div className="kpi-value">{data.operator.artifacts.count}</div>
							<div className="meta">
								{formatBytes(data.operator.artifacts.total_size_bytes)}
							</div>
						</Panel>
						<Panel title="Last operator snapshot">
							<div className="meta">
								{formatDateTime(data.operator.generated_at)}
							</div>
						</Panel>
					</div>
					<div className="detail-grid">
						<div className="stack">
							<Panel title="Worker states">
								<SummaryTable values={data.operator.workers} />
							</Panel>
							<Panel title="Job window">
								<SummaryTable values={data.operator.jobs} />
							</Panel>
						</div>
						<Panel title="Recent failures">
							{data.operator.recent_failures.length === 0 ? (
								<div className="empty-state">No recent failures.</div>
							) : (
								<table className="data-table">
									<thead>
										<tr>
											<th>Job</th>
											<th>Type</th>
											<th>Error</th>
											<th>Completed</th>
										</tr>
									</thead>
									<tbody>
										{data.operator.recent_failures.map((item) => (
											<tr key={item.job_id}>
												<td>
													<Link to={`/jobs/${item.job_id}`}>
														{item.job_id.slice(0, 8)}
													</Link>
												</td>
												<td>{item.job_type}</td>
												<td>{item.error_code ?? "n/a"}</td>
												<td>{formatDateTime(item.completed_at)}</td>
											</tr>
										))}
									</tbody>
								</table>
							)}
						</Panel>
					</div>
				</>
			) : null}
		</section>
	);
}

function WorkersPage({ api }: { api: ReturnType<typeof useApi> }): JSX.Element {
	const [state, setState] = useState("");
	const [search, setSearch] = useState("");
	const query = new URLSearchParams();
	query.set("limit", "50");
	if (state) query.set("state", state);
	if (search) query.set("search", search);

	const workers = usePollingData(
		() =>
			api.request<WorkerListResponse>(
				`/api/v1/operator/workers?${query.toString()}`,
			),
		[api, state, search],
	);

	return (
		<section className="stack">
			<header className="page-header">
				<div>
					<h1>Workers</h1>
					<p className="page-subtitle">
						List, filter and inspect paired workers.
					</p>
				</div>
				<span className="token-chip">Last refresh: {workers.refreshLabel}</span>
			</header>
			{workers.error ? (
				<div className="banner error">{workers.error}</div>
			) : null}
			<div className="toolbar">
				<label className="field-label">
					State
					<select
						className="select"
						onChange={(e) => setState(e.target.value)}
						value={state}
					>
						<option value="">All states</option>
						{[
							"online",
							"busy",
							"degraded",
							"offline",
							"draining",
							"disabled",
							"revoked",
						].map((value) => (
							<option key={value} value={value}>
								{value}
							</option>
						))}
					</select>
				</label>
				<label className="field-label">
					Search
					<input
						className="input"
						onChange={(e) => setSearch(e.target.value)}
						value={search}
					/>
				</label>
			</div>
			{workers.data ? (
				<table className="data-table">
					<thead>
						<tr>
							<th>Name</th>
							<th>State</th>
							<th>Trust</th>
							<th>Heartbeat</th>
							<th>Agent</th>
							<th>Attempts</th>
						</tr>
					</thead>
					<tbody>
						{workers.data.items.map((worker) => (
							<tr key={worker.worker_id}>
								<td>
									<Link to={`/workers/${worker.worker_id}`}>
										{worker.display_name}
									</Link>
								</td>
								<td>
									<span
										className="status-chip"
										data-tone={statusTone(worker.state)}
									>
										{worker.state}
									</span>
								</td>
								<td>{worker.trust_level}</td>
								<td>{formatDateTime(worker.last_heartbeat_at)}</td>
								<td>{worker.agent_version ?? "n/a"}</td>
								<td>{worker.active_attempt_count}</td>
							</tr>
						))}
					</tbody>
				</table>
			) : null}
		</section>
	);
}

function WorkerDetailPage({
	api,
}: { api: ReturnType<typeof useApi> }): JSX.Element {
	const { workerId = "" } = useParams();
	const navigate = useNavigate();
	const detail = usePollingData(
		() => api.request<WorkerSummary>(`/api/v1/operator/workers/${workerId}`),
		[api, workerId],
	);
	const [message, setMessage] = useState("");

	if (!workerId) {
		return <Navigate to="/workers" replace />;
	}

	const worker = detail.data;

	async function runAction(
		action: "drain" | "enable" | "disable" | "revoke",
	): Promise<void> {
		if (["drain", "disable", "revoke"].includes(action)) {
			const confirmed = window.confirm(`Confirm ${action} for this worker?`);
			if (!confirmed) {
				return;
			}
		}
		const updated = await api.request<WorkerSummary>(
			`/api/v1/operator/workers/${workerId}/${action}`,
			{
				method: "POST",
			},
		);
		setMessage(`Worker ${updated.display_name} updated via ${action}.`);
	}

	async function submitPolicy(formData: FormData): Promise<void> {
		const payload = {
			trust_level: String(formData.get("trust_level")) as TrustLevel,
			approved_capabilities: splitLines(
				String(formData.get("approved_capabilities") ?? ""),
			),
			allowed_job_types: splitLines(
				String(formData.get("allowed_job_types") ?? ""),
			),
			max_concurrent_jobs: Number(formData.get("max_concurrent_jobs") ?? 1),
		};
		const updated = await api.request<WorkerSummary>(
			`/api/v1/operator/workers/${workerId}/policy`,
			{
				method: "PATCH",
				headers: { "Content-Type": "application/json" },
				body: JSON.stringify(payload),
			},
		);
		setMessage(`Policy updated for ${updated.display_name}.`);
	}

	return (
		<section className="stack">
			<header className="page-header">
				<div>
					<h1>Worker detail</h1>
					<p className="page-subtitle">
						State, capabilities and control actions.
					</p>
				</div>
				<button
					className="ghost-button"
					onClick={() => navigate("/workers")}
					type="button"
				>
					Back
				</button>
			</header>
			{detail.error ? <div className="banner error">{detail.error}</div> : null}
			{message ? <div className="banner info">{message}</div> : null}
			{worker ? (
				<div className="detail-grid">
					<div className="panel">
						<h3>{worker.display_name}</h3>
						<div className="description-list">
							<div>
								<strong>State</strong>
								<span
									className="status-chip"
									data-tone={statusTone(worker.state)}
								>
									{worker.state}
								</span>
							</div>
							<div>
								<strong>Last heartbeat</strong>
								<span>{formatDateTime(worker.last_heartbeat_at)}</span>
							</div>
							<div>
								<strong>Agent version</strong>
								<span>{worker.agent_version ?? "n/a"}</span>
							</div>
							<div>
								<strong>Trust level</strong>
								<span>{worker.trust_level}</span>
							</div>
							<div>
								<strong>Reported capabilities</strong>
								<span>{worker.reported_capabilities.join(", ") || "none"}</span>
							</div>
							<div>
								<strong>Approved capabilities</strong>
								<span>{worker.approved_capabilities.join(", ") || "none"}</span>
							</div>
							<div>
								<strong>Effective capabilities</strong>
								<span>
									{worker.effective_capabilities.join(", ") || "none"}
								</span>
							</div>
							<div>
								<strong>Allowed job types</strong>
								<span>{worker.allowed_job_types.join(", ") || "none"}</span>
							</div>
							<div>
								<strong>Concurrency</strong>
								<span>
									{worker.active_attempt_count}/{worker.max_concurrent_jobs}{" "}
									active; {worker.available_execution_slots} slot(s) free
								</span>
							</div>
						</div>
						<div className="inline-actions section-spacing">
							<button
								className="ghost-button"
								onClick={() => void runAction("drain")}
								type="button"
							>
								Drain
							</button>
							<button
								className="ghost-button"
								onClick={() => void runAction("enable")}
								type="button"
							>
								Enable
							</button>
							<button
								className="ghost-button"
								data-testid="disable-worker-button"
								onClick={() => void runAction("disable")}
								type="button"
							>
								Disable
							</button>
							<button
								className="danger-button"
								onClick={() => void runAction("revoke")}
								type="button"
							>
								Revoke
							</button>
						</div>
					</div>
					<div className="panel">
						<h3>Update policy</h3>
						<form
							className="stack"
							onSubmit={(event) => {
								event.preventDefault();
								void submitPolicy(new FormData(event.currentTarget));
							}}
						>
							<label className="field-label">
								Trust level
								<select
									className="select"
									defaultValue={worker.trust_level}
									name="trust_level"
								>
									<option value="standard">standard</option>
									<option value="high">high</option>
								</select>
							</label>
							<label className="field-label">
								Approved capabilities
								<textarea
									className="textarea"
									defaultValue={worker.approved_capabilities.join("\n")}
									name="approved_capabilities"
								/>
							</label>
							<label className="field-label">
								Allowed job types
								<textarea
									className="textarea"
									defaultValue={worker.allowed_job_types.join("\n")}
									name="allowed_job_types"
								/>
							</label>
							<label className="field-label">
								Max concurrency
								<input
									className="input"
									defaultValue={worker.max_concurrent_jobs}
									min={1}
									max={32}
									name="max_concurrent_jobs"
									type="number"
								/>
							</label>
							<button className="button" type="submit">
								Save policy
							</button>
						</form>
					</div>
				</div>
			) : null}
		</section>
	);
}

function PairingsPage({
	api,
}: { api: ReturnType<typeof useApi> }): JSX.Element {
	const [created, setCreated] = useState<PairingCreateResponse | null>(null);
	const [selectedId, setSelectedId] = useState("");
	const [message, setMessage] = useState("");
	const pairings = usePollingData(
		() =>
			api.request<WorkerPairingListResponse>(
				"/api/v1/worker-pairings?limit=50",
			),
		[api],
	);
	const selected =
		pairings.data?.items.find((item) => item.pairing_id === selectedId) ??
		pairings.data?.items[0];

	useEffect(() => {
		if (!selectedId && pairings.data?.items[0]) {
			setSelectedId(pairings.data.items[0].pairing_id);
		}
	}, [pairings.data, selectedId]);

	async function createPairing(): Promise<void> {
		const result = await api.request<PairingCreateResponse>(
			"/api/v1/worker-pairings",
			{
				method: "POST",
			},
		);
		setCreated(result);
		setMessage("Pairing code created. Share it only with the worker operator.");
		setSelectedId(result.pairing_id);
	}

	async function approvePairing(formData: FormData): Promise<void> {
		if (!selected) return;
		await api.request(
			`/api/v1/worker-pairings/${selected.pairing_id}/approve`,
			{
				method: "POST",
				headers: { "Content-Type": "application/json" },
				body: JSON.stringify({
					display_name_override:
						String(formData.get("display_name_override") ?? "") || null,
					trust_level: String(formData.get("trust_level")) as TrustLevel,
					approved_capabilities: splitLines(
						String(formData.get("approved_capabilities") ?? ""),
					),
					allowed_job_types: splitLines(
						String(formData.get("allowed_job_types") ?? ""),
					),
					max_concurrent_jobs: Number(formData.get("max_concurrent_jobs") ?? 1),
				}),
			},
		);
		setMessage(
			"Pairing approved. Worker credential will be delivered exactly once to the worker.",
		);
	}

	async function rejectPairing(): Promise<void> {
		if (!selected) return;
		if (!window.confirm("Reject this pairing request?")) {
			return;
		}
		await api.request(`/api/v1/worker-pairings/${selected.pairing_id}/reject`, {
			method: "POST",
		});
		setMessage("Pairing rejected.");
	}

	return (
		<section className="stack">
			<header className="page-header">
				<div>
					<h1>Worker pairing</h1>
					<p className="page-subtitle">
						Create one-time pairing codes, inspect claims and approve or reject
						requests.
					</p>
				</div>
				<button
					className="button"
					onClick={() => void createPairing()}
					type="button"
				>
					Create pairing code
				</button>
			</header>
			{pairings.error ? (
				<div className="banner error">{pairings.error}</div>
			) : null}
			{message ? <div className="banner info">{message}</div> : null}
			{created ? (
				<div className="panel">
					<h3>Latest pairing code</h3>
					<div className="code-block">{created.pairing_code}</div>
					<p className="hint">
						Expires at {formatDateTime(created.expires_at)}
					</p>
				</div>
			) : null}
			<div className="detail-grid">
				<div className="panel">
					<h3>Pairing requests</h3>
					{pairings.data?.items.length ? (
						<table className="data-table">
							<thead>
								<tr>
									<th>Requested name</th>
									<th>State</th>
									<th>Claimed</th>
									<th>Expires</th>
								</tr>
							</thead>
							<tbody>
								{pairings.data.items.map((item) => (
									<tr key={item.pairing_id}>
										<td>
											<button
												className="ghost-button"
												onClick={() => setSelectedId(item.pairing_id)}
												type="button"
											>
												{item.display_name_requested ?? "Awaiting claim"}
											</button>
										</td>
										<td>
											<span
												className="status-chip"
												data-tone={statusTone(item.state)}
											>
												{item.state}
											</span>
										</td>
										<td>{formatDateTime(item.claimed_at)}</td>
										<td>{formatDateTime(item.pairing_code_expires_at)}</td>
									</tr>
								))}
							</tbody>
						</table>
					) : (
						<div className="empty-state">No pairing requests yet.</div>
					)}
				</div>
				<div className="panel">
					<h3>Selected pairing</h3>
					{selected ? (
						<div className="stack">
							<div className="description-list">
								<div>
									<strong>Requested display name</strong>
									<span>
										{selected.display_name_requested ??
											"Waiting for worker claim"}
									</span>
								</div>
								<div>
									<strong>Effective display name</strong>
									<span>{selected.display_name_effective ?? "n/a"}</span>
								</div>
								<div>
									<strong>Worker ID</strong>
									<span>{selected.worker_id ?? "Not claimed yet"}</span>
								</div>
								<div>
									<strong>Reported capabilities</strong>
									<span>
										{selected.reported_capabilities.join(", ") || "none"}
									</span>
								</div>
								<div>
									<strong>Credential delivery</strong>
									<span>
										{selected.credential_delivered_at
											? "Delivered"
											: "Pending / one-time only"}
									</span>
								</div>
							</div>
							{selected.state === "pending" ? (
								<form
									className="stack"
									onSubmit={(event) => {
										event.preventDefault();
										void approvePairing(new FormData(event.currentTarget));
									}}
								>
									<label className="field-label">
										Display name override
										<input
											className="input"
											defaultValue={selected.display_name_requested ?? ""}
											name="display_name_override"
										/>
									</label>
									<label className="field-label">
										Trust level
										<select
											className="select"
											defaultValue="standard"
											name="trust_level"
										>
											<option value="standard">standard</option>
											<option value="high">high</option>
										</select>
									</label>
									<label className="field-label">
										Approved capabilities
										<textarea
											className="textarea"
											defaultValue={selected.reported_capabilities.join("\n")}
											name="approved_capabilities"
										/>
									</label>
									<label className="field-label">
										Allowed job types
										<textarea
											className="textarea"
											defaultValue="echo"
											name="allowed_job_types"
										/>
									</label>
									<label className="field-label">
										Maximum concurrency
										<input
											className="input"
											defaultValue={selected.max_concurrent_jobs ?? 1}
											min={1}
											max={32}
											name="max_concurrent_jobs"
											type="number"
										/>
									</label>
									<div className="inline-actions">
										<button className="button" type="submit">
											Approve
										</button>
										<button
											className="danger-button"
											onClick={() => void rejectPairing()}
											type="button"
										>
											Reject
										</button>
									</div>
								</form>
							) : null}
						</div>
					) : (
						<div className="empty-state">Select a pairing request.</div>
					)}
				</div>
			</div>
		</section>
	);
}

function JobsPage({ api }: { api: ReturnType<typeof useApi> }): JSX.Element {
	const [state, setState] = useState("");
	const [jobType, setJobType] = useState("");
	const [message, setMessage] = useState("");
	const query = new URLSearchParams({ limit: "50" });
	if (state) query.set("state", state);
	if (jobType) query.set("job_type", jobType);

	const jobs = usePollingData(
		() =>
			api.request<JobListResponse>(`/api/v1/operator/jobs?${query.toString()}`),
		[api, state, jobType],
	);

	async function createEcho(formData: FormData): Promise<void> {
		const result = await api.request<CreateJobResponse>("/api/v1/jobs", {
			method: "POST",
			headers: { "Content-Type": "application/json" },
			body: JSON.stringify({
				job_type: "echo",
				priority: 0,
				payload: { message: String(formData.get("message") ?? "") },
				required_capabilities: [],
				required_trust_level: "standard",
				max_attempts: 2,
			}),
		});
		setMessage(`Echo job created: ${result.job_id}`);
	}

	async function createPythonDraft(formData: FormData): Promise<void> {
		const file = formData.get("script") as File | null;
		if (!file) {
			throw createApiError("Python script file is required.");
		}
		const draft = await api.request<CreateJobResponse>("/api/v1/jobs", {
			method: "POST",
			headers: { "Content-Type": "application/json" },
			body: JSON.stringify({
				job_type: "python_script",
				priority: 0,
				payload: {},
				required_capabilities: [],
				required_trust_level: "standard",
				max_attempts: 2,
			}),
		});
		const artifactForm = new FormData();
		artifactForm.set("logical_path", "main.py");
		artifactForm.set("upload", file);
		const artifact = await api.request<Artifact>(
			`/api/v1/jobs/${draft.job_id}/artifacts/input`,
			{
				method: "POST",
				body: artifactForm,
			},
		);
		const detail = await api.request<JobDetail>(
			`/api/v1/jobs/${draft.job_id}/enqueue`,
			{
				method: "POST",
				headers: { "Content-Type": "application/json" },
				body: JSON.stringify({
					schema_version: 1,
					script_artifact_id: artifact.artifact_id,
					arguments: splitLines(String(formData.get("arguments") ?? "")),
				}),
			},
		);
		setMessage(`python_script job queued: ${detail.job_id}`);
	}

	return (
		<section className="stack">
			<header className="page-header">
				<div>
					<h1>Jobs</h1>
					<p className="page-subtitle">
						Create jobs, filter the queue and inspect execution results.
					</p>
				</div>
				<span className="token-chip">Last refresh: {jobs.refreshLabel}</span>
			</header>
			{jobs.error ? <div className="banner error">{jobs.error}</div> : null}
			{message ? <div className="banner info">{message}</div> : null}
			<div className="detail-grid">
				<div className="stack">
					<div className="toolbar">
						<label className="field-label">
							State
							<select
								className="select"
								onChange={(e) => setState(e.target.value)}
								value={state}
							>
								<option value="">All</option>
								{[
									"created",
									"queued",
									"running",
									"completed",
									"failed",
									"cancelled",
								].map((value) => (
									<option key={value} value={value}>
										{value}
									</option>
								))}
							</select>
						</label>
						<label className="field-label">
							Job type
							<select
								className="select"
								onChange={(e) => setJobType(e.target.value)}
								value={jobType}
							>
								<option value="">All</option>
								<option value="echo">echo</option>
								<option value="python_script">python_script</option>
							</select>
						</label>
					</div>
					{jobs.data ? (
						<table className="data-table">
							<thead>
								<tr>
									<th>Job</th>
									<th>Type</th>
									<th>State</th>
									<th>Worker</th>
									<th>Error</th>
								</tr>
							</thead>
							<tbody>
								{jobs.data.items.map((job) => (
									<tr key={job.job_id}>
										<td>
											<Link to={`/jobs/${job.job_id}`}>
												{job.job_id.slice(0, 8)}
											</Link>
										</td>
										<td>{job.job_type}</td>
										<td>
											<span
												className="status-chip"
												data-tone={statusTone(job.state)}
											>
												{job.state}
											</span>
										</td>
										<td>{job.current_or_last_worker_display_name ?? "n/a"}</td>
										<td>{job.failure_summary?.error_code ?? "n/a"}</td>
									</tr>
								))}
							</tbody>
						</table>
					) : null}
				</div>
				<div className="stack">
					<div className="panel">
						<h3>Create echo job</h3>
						<form
							className="stack"
							onSubmit={(event) => {
								event.preventDefault();
								void createEcho(new FormData(event.currentTarget));
							}}
						>
							<label className="field-label">
								Message
								<input className="input" name="message" />
							</label>
							<button className="button" type="submit">
								Create echo job
							</button>
						</form>
					</div>
					<div className="panel">
						<h3>Create python_script job</h3>
						<form
							className="stack"
							onSubmit={(event) => {
								event.preventDefault();
								void createPythonDraft(new FormData(event.currentTarget));
							}}
						>
							<label className="field-label">
								Python file
								<input
									accept=".py,text/x-python"
									className="input"
									name="script"
									type="file"
								/>
							</label>
							<label className="field-label">
								Arguments
								<textarea
									className="textarea"
									name="arguments"
									placeholder="One argument per line"
								/>
							</label>
							<button className="button" type="submit">
								Upload and enqueue
							</button>
						</form>
					</div>
				</div>
			</div>
		</section>
	);
}

function JobDetailPage({
	api,
}: { api: ReturnType<typeof useApi> }): JSX.Element {
	const { jobId = "" } = useParams();
	const [message, setMessage] = useState("");
	const activeInterval = useRef(10000);
	const detail = usePollingData(
		() => api.request<JobDetail>(`/api/v1/operator/jobs/${jobId}`),
		[api, jobId],
		{ intervalMs: activeInterval.current },
	);

	const job = detail.data;
	useEffect(() => {
		if (
			job?.state === "running" ||
			job?.state === "queued" ||
			job?.state === "created"
		) {
			activeInterval.current = 8000;
		} else {
			activeInterval.current = 30000;
		}
	}, [job?.state]);

	if (!jobId) {
		return <Navigate to="/jobs" replace />;
	}

	async function cancelJob(): Promise<void> {
		const cancelled = await api.request<JobDetail>(
			`/api/v1/operator/jobs/${jobId}/cancel`,
			{
				method: "POST",
			},
		);
		setMessage(`Job ${cancelled.job_id} is now ${cancelled.state}.`);
	}

	return (
		<section className="stack">
			<header className="page-header">
				<div>
					<h1>Job detail</h1>
					<p className="page-subtitle">
						Attempts, artifacts, payload summary and result rendering.
					</p>
				</div>
				<span className="token-chip">Last refresh: {detail.refreshLabel}</span>
			</header>
			{detail.error ? <div className="banner error">{detail.error}</div> : null}
			{message ? <div className="banner info">{message}</div> : null}
			{job ? (
				<div className="stack">
					<div className="panel">
						<div className="inline-actions">
							<span className="status-chip" data-tone={statusTone(job.state)}>
								{job.state}
							</span>
							<button
								className="ghost-button"
								onClick={() => void cancelJob()}
								type="button"
							>
								Cancel job
							</button>
						</div>
						<div className="description-list section-spacing">
							<div>
								<strong>Job type</strong>
								<span>{job.job_type}</span>
							</div>
							<div>
								<strong>Execution profile</strong>
								<span>{job.execution_profile ?? "n/a"}</span>
							</div>
							<div>
								<strong>Required capabilities</strong>
								<span>{job.required_capabilities.join(", ") || "none"}</span>
							</div>
							<div>
								<strong>Created</strong>
								<span>{formatDateTime(job.created_at)}</span>
							</div>
							<div>
								<strong>Started</strong>
								<span>{formatDateTime(job.started_at)}</span>
							</div>
							<div>
								<strong>Completed</strong>
								<span>{formatDateTime(job.completed_at)}</span>
							</div>
						</div>
					</div>
					<div className="detail-grid">
						<div className="stack">
							<Panel title="Payload summary">
								<pre className="code-block">
									{JSON.stringify(job.payload_summary, null, 2)}
								</pre>
							</Panel>
							<Panel title="Result">
								{job.result ? (
									<pre className="code-block">
										{JSON.stringify(job.result, null, 2)}
									</pre>
								) : (
									<div className="empty-state">No result yet.</div>
								)}
							</Panel>
							<Panel title="Attempts">
								{job.attempts.length ? (
									<table className="data-table">
										<thead>
											<tr>
												<th>#</th>
												<th>Worker</th>
												<th>State</th>
												<th>Error</th>
												<th>Started</th>
											</tr>
										</thead>
										<tbody>
											{job.attempts.map((attempt) => (
												<tr key={attempt.attempt_id}>
													<td>{attempt.attempt_number}</td>
													<td>
														{attempt.worker_display_name ??
															attempt.worker_id ??
															"n/a"}
													</td>
													<td>{attempt.state}</td>
													<td>
														{attempt.error_code ? (
															<span>
																{attempt.error_code}: {attempt.error_message}
															</span>
														) : (
															"n/a"
														)}
													</td>
													<td>{formatDateTime(attempt.started_at)}</td>
												</tr>
											))}
										</tbody>
									</table>
								) : (
									<div className="empty-state">No attempts yet.</div>
								)}
							</Panel>
						</div>
						<div className="stack">
							<Panel title="Artifacts">
								{job.artifacts.length ? (
									<table className="data-table">
										<thead>
											<tr>
												<th>Role</th>
												<th>Path</th>
												<th>SHA-256</th>
												<th />
											</tr>
										</thead>
										<tbody>
											{job.artifacts.map((artifact) => (
												<tr key={artifact.artifact_id}>
													<td>{artifact.role}</td>
													<td>{artifact.logical_path}</td>
													<td>{artifact.sha256.slice(0, 16)}…</td>
													<td>
														<button
															className="ghost-button"
															onClick={() =>
																void api.downloadArtifact(artifact)
															}
															type="button"
														>
															Download
														</button>
													</td>
												</tr>
											))}
										</tbody>
									</table>
								) : (
									<div className="empty-state">No artifacts attached.</div>
								)}
							</Panel>
							<Panel title="Audit event identifiers">
								{job.audit_event_ids.length ? (
									<ul>
										{job.audit_event_ids.map((eventId) => (
											<li key={eventId}>{eventId}</li>
										))}
									</ul>
								) : (
									<div className="empty-state">No audit events exposed.</div>
								)}
							</Panel>
						</div>
					</div>
				</div>
			) : null}
		</section>
	);
}

function SchemaBlock({
	summary,
	value,
}: {
	summary: string;
	value: unknown;
}): JSX.Element {
	return (
		<details className="json-details">
			<summary>{summary}</summary>
			<pre className="code-block">{renderJsonText(value)}</pre>
		</details>
	);
}

function InstructionsBlock({
	text,
}: {
	text: string;
}): JSX.Element {
	return <pre className="plain-text-block">{text}</pre>;
}

function SkillKindBadge({
	value,
}: {
	value: SkillKind;
}): JSX.Element {
	return (
		<span className="status-chip" data-tone={skillKindTone(value)}>
			{value}
		</span>
	);
}

function SkillRegistryNotices(): JSX.Element {
	return (
		<div className="stack">
			<div className="banner info">
				Skill Registry V1B is informational in this milestone. Skill
				installation, approval, review and execution are not yet implemented.
			</div>
			<div className="banner info">
				Requested permissions are not granted authority. Bundled scripts and
				resources remain inert metadata. Tool Registry remains the execution
				gateway.
			</div>
		</div>
	);
}

function SkillsPage({ api }: { api: ReturnType<typeof useApi> }): JSX.Element {
	const [cursor, setCursor] = useState<string | null>(null);
	const [history, setHistory] = useState<string[]>([]);
	const skills = usePollingData(() => {
		const query = new URLSearchParams({ limit: "25" });
		if (cursor) {
			query.set("cursor", cursor);
		}
		return api.request<SkillListResponse>(
			`/api/v1/operator/skills?${query.toString()}`,
		);
	}, [api, cursor]);

	function goNext(): void {
		if (!skills.data?.next_cursor) {
			return;
		}
		setHistory((current) => [...current, cursor ?? ""]);
		setCursor(skills.data.next_cursor);
	}

	function goPrevious(): void {
		setHistory((current) => {
			const next = [...current];
			const previousCursor = next.pop() ?? "";
			setCursor(previousCursor || null);
			return next;
		});
	}

	return (
		<section className="stack">
			<header className="page-header">
				<div>
					<h1>Skill Registry</h1>
					<p className="page-subtitle">
						Read-only catalog of canonical native skills and their active
						immutable versions.
					</p>
				</div>
				<span className="token-chip">Last refresh: {skills.refreshLabel}</span>
			</header>
			<SkillRegistryNotices />
			{skills.error ? <div className="banner error">{skills.error}</div> : null}
			{skills.loading && !skills.data ? (
				<div className="empty-state">Loading Skill Registry…</div>
			) : null}
			{skills.data?.items.length === 0 ? (
				<div className="empty-state">No skills registered.</div>
			) : null}
			{skills.data?.items.length ? (
				<>
					<table className="data-table">
						<thead>
							<tr>
								<th>Skill</th>
								<th>Kind</th>
								<th>Active version</th>
								<th>Enabled</th>
								<th>Imported format</th>
								<th>Deprecation</th>
								<th>Tools</th>
								<th>Resources</th>
								<th>Created</th>
							</tr>
						</thead>
						<tbody>
							{skills.data.items.map((skill) => (
								<tr key={skill.skill_id}>
									<td>
										<div>
											<Link to={`/skills/${skill.skill_id}`}>{skill.name}</Link>
										</div>
										<div className="meta">{skill.skill_id}</div>
										<div className="meta">{skill.description}</div>
									</td>
									<td>
										<SkillKindBadge value={skill.skill_kind} />
										<div className="meta section-spacing-tight">
											{skillKindDescription(skill.skill_kind)}
										</div>
									</td>
									<td>{skill.active_version}</td>
									<td>
										<span
											className="status-chip"
											data-tone={skill.enabled ? "online" : "disabled"}
										>
											{skill.enabled ? "enabled" : "disabled"}
										</span>
									</td>
									<td>{skill.imported_source_format}</td>
									<td>
										<span
											className="status-chip"
											data-tone={deprecationTone(skill.deprecation_state)}
										>
											{skill.deprecation_state}
										</span>
									</td>
									<td>{skill.allowed_tool_count}</td>
									<td>{skill.resource_count}</td>
									<td>{formatDateTime(skill.created_at)}</td>
								</tr>
							))}
						</tbody>
					</table>
					<div className="inline-actions">
						<button
							className="ghost-button"
							disabled={history.length === 0}
							onClick={goPrevious}
							type="button"
						>
							Previous
						</button>
						<button
							className="ghost-button"
							disabled={!skills.data.next_cursor}
							onClick={goNext}
							type="button"
						>
							Next
						</button>
					</div>
				</>
			) : null}
		</section>
	);
}

function SkillDetailPage({
	api,
}: { api: ReturnType<typeof useApi> }): JSX.Element {
	const { skillId = "" } = useParams();
	const navigate = useNavigate();
	const detail = usePollingData(
		() => api.request<SkillDetail>(`/api/v1/operator/skills/${skillId}`),
		[api, skillId],
	);

	if (!skillId) {
		return <Navigate to="/skills" replace />;
	}

	const skill = detail.data;

	return (
		<section className="stack">
			<header className="page-header">
				<div>
					<h1>Skill detail</h1>
					<p className="page-subtitle">
						Read-only view of the stable skill definition and its active
						immutable version.
					</p>
				</div>
				<div className="inline-actions">
					<Link className="ghost-button" to={`/skills/${skillId}/versions`}>
						View versions
					</Link>
					<button
						className="ghost-button"
						onClick={() => navigate("/skills")}
						type="button"
					>
						Back
					</button>
				</div>
			</header>
			<SkillRegistryNotices />
			{detail.error ? <div className="banner error">{detail.error}</div> : null}
			{detail.loading && !skill ? (
				<div className="empty-state">Loading skill detail…</div>
			) : null}
			{skill ? (
				<div className="stack">
					<div className="detail-grid">
						<div className="panel">
							<h3>Skill Definition</h3>
							<div className="description-list">
								<div>
									<strong>Skill ID</strong>
									<span>{skill.skill_id}</span>
								</div>
								<div>
									<strong>Name</strong>
									<span>{skill.name}</span>
								</div>
								<div>
									<strong>Description</strong>
									<span>{skill.description}</span>
								</div>
								<div>
									<strong>Created</strong>
									<span>{formatDateTime(skill.created_at)}</span>
								</div>
								<div>
									<strong>Enabled state</strong>
									<span
										className="status-chip"
										data-tone={skill.enabled ? "online" : "disabled"}
									>
										{skill.enabled ? "enabled" : "disabled"}
									</span>
								</div>
								<div>
									<strong>Read-only status</strong>
									<span>informational only</span>
								</div>
							</div>
						</div>
						<div className="panel">
							<h3>Active Skill Version</h3>
							<div className="description-list">
								<div>
									<strong>Active version</strong>
									<span>{skill.active_version}</span>
								</div>
								<div>
									<strong>Skill kind</strong>
									<div className="stack compact-stack">
										<SkillKindBadge value={skill.skill_kind} />
										<span className="meta">
											{skillKindDescription(skill.skill_kind)}
										</span>
									</div>
								</div>
								<div>
									<strong>Format version</strong>
									<span>{skill.format_version}</span>
								</div>
								<div>
									<strong>Immutable package hash</strong>
									<span>{skill.immutable_package_hash}</span>
								</div>
								<div>
									<strong>Imported source format</strong>
									<span>{skill.imported_source_format}</span>
								</div>
								<div>
									<strong>Deprecation state</strong>
									<span
										className="status-chip"
										data-tone={deprecationTone(skill.deprecation_state)}
									>
										{skill.deprecation_state}
									</span>
								</div>
							</div>
						</div>
					</div>
					<div className="panel">
						<h3>Instructions</h3>
						<p className="meta">
							Instruction text is rendered as untrusted plain text only.
						</p>
						<InstructionsBlock text={skill.instructions_text} />
					</div>
					<div className="detail-grid">
						<div className="panel">
							<h3>Requested Permissions</h3>
							<p className="meta">
								Requested permissions are not granted authority.
							</p>
							<SchemaBlock
								summary="Permission scopes JSON"
								value={skill.permission_scopes}
							/>
							<div className="description-list section-spacing">
								<div>
									<strong>Required capabilities</strong>
									<span>{formatList(skill.required_capabilities)}</span>
								</div>
							</div>
						</div>
						<div className="panel">
							<h3>Allowed Tools</h3>
							{skill.allowed_tools.length ? (
								<table className="data-table">
									<thead>
										<tr>
											<th>Tool ID</th>
											<th>Required</th>
										</tr>
									</thead>
									<tbody>
										{skill.allowed_tools.map((tool) => (
											<tr key={tool.tool_id}>
												<td>{tool.tool_id}</td>
												<td>{formatBoolean(tool.required)}</td>
											</tr>
										))}
									</tbody>
								</table>
							) : (
								<div className="empty-state">No allowed tools declared.</div>
							)}
						</div>
					</div>
					<div className="detail-grid">
						<div className="panel">
							<h3>Compatibility</h3>
							<SchemaBlock
								summary="Compatibility metadata JSON"
								value={skill.compatibility_metadata}
							/>
							<SchemaBlock summary="Model hints JSON" value={skill.model_hints} />
							<SchemaBlock
								summary="Evaluation criteria JSON"
								value={skill.evaluation_criteria}
							/>
							<SchemaBlock summary="Examples JSON" value={skill.examples} />
						</div>
						<div className="panel">
							<h3>Worker Requirements</h3>
							<p className="meta">
								Future Worker Agent diagnostics only. No automatic installers.
							</p>
							<div className="description-list">
								<div>
									<strong>Required runtime families</strong>
									<span>
										{formatUnknownStringList(
											skill.worker_environment_requirements
												.required_runtime_families,
										)}
									</span>
								</div>
								<div>
									<strong>Minimum Python version</strong>
									<span>
										{formatUnknownScalar(
											skill.worker_environment_requirements
												.minimum_python_version,
										)}
									</span>
								</div>
								<div>
									<strong>Docker requirement</strong>
									<span>
										{formatUnknownBoolean(
											skill.worker_environment_requirements.docker_required,
										)}
									</span>
								</div>
								<div>
									<strong>Worker capabilities</strong>
									<span>
										{formatUnknownStringList(
											skill.worker_environment_requirements
												.required_registered_worker_capabilities,
										)}
									</span>
								</div>
								<div>
									<strong>Optional system packages</strong>
									<span>
										{formatUnknownStringList(
											skill.worker_environment_requirements
												.optional_system_packages,
										)}
									</span>
								</div>
								<div>
									<strong>Minimum memory</strong>
									<span>
										{formatMaybeNumber(
											skill.worker_environment_requirements.minimum_memory_mb,
											"MB",
										)}
									</span>
								</div>
								<div>
									<strong>Minimum disk</strong>
									<span>
										{formatMaybeNumber(
											skill.worker_environment_requirements.minimum_disk_mb,
											"MB",
										)}
									</span>
								</div>
								<div>
									<strong>Supported operating systems</strong>
									<span>
										{formatUnknownStringList(
											skill.worker_environment_requirements
												.supported_operating_systems,
										)}
									</span>
								</div>
								<div>
									<strong>Architecture</strong>
									<span>
										{formatUnknownStringList(
											skill.worker_environment_requirements
												.architecture_constraints,
										)}
									</span>
								</div>
								<div>
									<strong>GPU requirements</strong>
									<span>
										{formatUnknownScalar(
											skill.worker_environment_requirements.gpu_requirements,
										)}
									</span>
								</div>
							</div>
						</div>
					</div>
					<div className="detail-grid">
						<div className="panel">
							<h3>Resources</h3>
							<p className="meta">
								Bundled scripts and resources are inert metadata in V1B.
							</p>
							{skill.resources.length ? (
								<div className="stack">
									<table className="data-table">
										<thead>
											<tr>
												<th>Logical path</th>
												<th>Kind</th>
												<th>Content type</th>
												<th>Size</th>
												<th>SHA-256</th>
												<th>Required</th>
												<th>Executable</th>
											</tr>
										</thead>
										<tbody>
											{skill.resources.map((resource) => (
												<tr key={resource.logical_path}>
													<td>
														<div>{resource.logical_path}</div>
														{resource.description ? (
															<div className="meta">{resource.description}</div>
														) : null}
													</td>
													<td>{resource.resource_kind}</td>
													<td>{resource.content_type}</td>
													<td>{formatBytes(resource.size_bytes)}</td>
													<td>{resource.sha256}</td>
													<td>{formatBoolean(resource.required)}</td>
													<td>{formatBoolean(resource.executable_indicator)}</td>
												</tr>
											))}
										</tbody>
									</table>
									{skill.resources.some((resource) => resource.executable_indicator) ? (
										<div className="banner warning">
											Some resources carry an executable indicator, but they remain
											inert and cannot execute through Skill Registry V1B.
										</div>
									) : null}
								</div>
							) : (
								<div className="empty-state">No resource metadata declared.</div>
							)}
						</div>
						<div className="panel">
							<h3>Provenance</h3>
							<SchemaBlock summary="Provenance JSON" value={skill.provenance} />
						</div>
					</div>
					<div className="panel">
						<h3>Schemas</h3>
						<div className="stack">
							<SchemaBlock summary="Input schema" value={skill.input_schema} />
							<SchemaBlock summary="Output schema" value={skill.output_schema} />
						</div>
					</div>
				</div>
			) : null}
		</section>
	);
}

function SkillVersionsPage({
	api,
}: { api: ReturnType<typeof useApi> }): JSX.Element {
	const { skillId = "" } = useParams();
	const navigate = useNavigate();
	const versions = usePollingData(
		() =>
			api.request<SkillVersionListResponse>(
				`/api/v1/operator/skills/${skillId}/versions`,
			),
		[api, skillId],
	);

	if (!skillId) {
		return <Navigate to="/skills" replace />;
	}

	return (
		<section className="stack">
			<header className="page-header">
				<div>
					<h1>Skill version history</h1>
					<p className="page-subtitle">
						Read-only immutable version history for <code>{skillId}</code>.
					</p>
				</div>
				<div className="inline-actions">
					<Link className="ghost-button" to={`/skills/${skillId}`}>
						Back to detail
					</Link>
					<button
						className="ghost-button"
						onClick={() => navigate("/skills")}
						type="button"
					>
						Back to registry
					</button>
				</div>
			</header>
			<SkillRegistryNotices />
			{versions.error ? <div className="banner error">{versions.error}</div> : null}
			{versions.loading && !versions.data ? (
				<div className="empty-state">Loading skill versions…</div>
			) : null}
			{versions.data?.items.length === 0 ? (
				<div className="empty-state">No skill versions found.</div>
			) : null}
			{versions.data?.items.length ? (
				<div className="stack">
					{versions.data.items.map((version) => (
						<div className="panel" key={`${version.skill_id}:${version.version}`}>
							<div className="page-header">
								<div>
									<h3>{version.name}</h3>
									<p className="page-subtitle">
										{version.version} · {version.description}
									</p>
								</div>
								<div className="inline-actions">
									<span
										className="status-chip"
										data-tone={version.is_active ? "online" : "disabled"}
									>
										{version.is_active ? "active" : "inactive"}
									</span>
									<span
										className="status-chip"
										data-tone={version.enabled ? "online" : "disabled"}
									>
										{version.enabled ? "enabled" : "disabled"}
									</span>
								</div>
							</div>
							<div className="detail-grid">
								<div className="description-list">
									<div>
										<strong>Package hash</strong>
										<span>{version.immutable_package_hash}</span>
									</div>
									<div>
										<strong>Format version</strong>
										<span>{version.format_version}</span>
									</div>
									<div>
										<strong>Skill kind</strong>
										<div className="stack compact-stack">
											<SkillKindBadge value={version.skill_kind} />
											<span className="meta">
												{skillKindDescription(version.skill_kind)}
											</span>
										</div>
									</div>
									<div>
										<strong>Created</strong>
										<span>{formatDateTime(version.created_at)}</span>
									</div>
								</div>
								<div className="description-list">
									<div>
										<strong>Imported source format</strong>
										<span>{version.imported_source_format}</span>
									</div>
									<div>
										<strong>Deprecation state</strong>
										<span
											className="status-chip"
											data-tone={deprecationTone(version.deprecation_state)}
										>
											{version.deprecation_state}
										</span>
									</div>
									<div>
										<strong>Provenance</strong>
										<pre className="code-block">
											{renderJsonText(version.provenance)}
										</pre>
									</div>
								</div>
							</div>
						</div>
					))}
				</div>
			) : null}
		</section>
	);
}

function ToolsPage({ api }: { api: ReturnType<typeof useApi> }): JSX.Element {
	const [cursor, setCursor] = useState<string | null>(null);
	const [history, setHistory] = useState<string[]>([]);
	const tools = usePollingData(() => {
		const query = new URLSearchParams({ limit: "25" });
		if (cursor) {
			query.set("cursor", cursor);
		}
		return api.request<ToolListResponse>(
			`/api/v1/operator/tools?${query.toString()}`,
		);
	}, [api, cursor]);

	function goNext(): void {
		if (!tools.data?.next_cursor) {
			return;
		}
		setHistory((current) => [...current, cursor ?? ""]);
		setCursor(tools.data.next_cursor);
	}

	function goPrevious(): void {
		setHistory((current) => {
			const next = [...current];
			const previousCursor = next.pop() ?? "";
			setCursor(previousCursor || null);
			return next;
		});
	}

	return (
		<section className="stack">
			<header className="page-header">
				<div>
					<h1>Tool Registry</h1>
					<p className="page-subtitle">
						Read-only catalog of registered tools, active versions and worker
						runtime bindings.
					</p>
				</div>
				<span className="token-chip">Last refresh: {tools.refreshLabel}</span>
			</header>
			<div className="banner info">
				Tool Registry V1B is informational only. Activation and mutation are not
				available in this view.
			</div>
			{tools.error ? <div className="banner error">{tools.error}</div> : null}
			{tools.loading && !tools.data ? (
				<div className="empty-state">Loading Tool Registry…</div>
			) : null}
			{tools.data?.items.length === 0 ? (
				<div className="empty-state">No tools registered.</div>
			) : null}
			{tools.data?.items.length ? (
				<>
					<table className="data-table">
						<thead>
							<tr>
								<th>Tool</th>
								<th>Enabled</th>
								<th>Active version</th>
								<th>Risk</th>
								<th>Execution</th>
								<th>Binding</th>
								<th>Capabilities</th>
								<th>Trust</th>
							</tr>
						</thead>
						<tbody>
							{tools.data.items.map((tool) => (
								<tr key={tool.tool_id}>
									<td>
										<div>
											<Link to={`/tools/${tool.tool_id}`}>{tool.name}</Link>
										</div>
										<div className="meta">{tool.tool_id}</div>
										<div className="meta">{tool.description}</div>
									</td>
									<td>
										<span
											className="status-chip"
											data-tone={tool.enabled ? "online" : "disabled"}
										>
											{tool.enabled ? "enabled" : "disabled"}
										</span>
									</td>
									<td>{tool.active_version}</td>
									<td>
										<span
											className="status-chip"
											data-tone={riskTone(tool.risk_level)}
										>
											{tool.risk_level}
										</span>
									</td>
									<td>
										<span
											className="status-chip"
											data-tone={
												tool.execution_location === "control_plane"
													? "error"
													: "busy"
											}
										>
											{executionLocationLabel(tool.execution_location)}
										</span>
									</td>
									<td>{bindingSummary(tool.binding)}</td>
									<td>{formatList(tool.required_worker_capabilities)}</td>
									<td>
										<span
											className="status-chip"
											data-tone={trustTone(tool.required_trust_level)}
										>
											{tool.required_trust_level}
										</span>
									</td>
								</tr>
							))}
						</tbody>
					</table>
					<div className="inline-actions">
						<button
							className="ghost-button"
							disabled={history.length === 0}
							onClick={goPrevious}
							type="button"
						>
							Previous
						</button>
						<button
							className="ghost-button"
							disabled={!tools.data.next_cursor}
							onClick={goNext}
							type="button"
						>
							Next
						</button>
					</div>
				</>
			) : null}
		</section>
	);
}

function ToolDetailPage({
	api,
}: { api: ReturnType<typeof useApi> }): JSX.Element {
	const { toolId = "" } = useParams();
	const navigate = useNavigate();
	const [refreshKey, setRefreshKey] = useState(0);
	const [message, setMessage] = useState("");
	const [actionError, setActionError] = useState("");
	const [pendingAction, setPendingAction] = useState<"enable" | "disable" | "">(
		"",
	);
	const detail = usePollingData(
		() => api.request<ToolDetail>(`/api/v1/operator/tools/${toolId}`),
		[api, toolId, refreshKey],
	);

	if (!toolId) {
		return <Navigate to="/tools" replace />;
	}

	const tool = detail.data;

	async function runMutation(action: "enable" | "disable"): Promise<void> {
		if (!tool) {
			return;
		}
		const confirmed = window.confirm(
			`Confirm ${action} for tool ${tool.tool_id}?`,
		);
		if (!confirmed) {
			return;
		}
		setPendingAction(action);
		setMessage("");
		setActionError("");
		try {
			const updated = await api.request<ToolDetail>(
				`/api/v1/operator/tools/${toolId}/${action}`,
				{ method: "POST" },
			);
			setMessage(
				`Tool ${updated.tool_id} is now ${updated.enabled ? "enabled" : "disabled"}.`,
			);
			setRefreshKey((current) => current + 1);
		} catch (error) {
			setActionError(
				error instanceof Error ? error.message : "Tool mutation failed.",
			);
		} finally {
			setPendingAction("");
		}
	}

	return (
		<section className="stack">
			<header className="page-header">
				<div>
					<h1>Tool detail</h1>
					<p className="page-subtitle">
						Read-only manifest view for the active tool version and its runtime
						binding.
					</p>
				</div>
				<div className="inline-actions">
					<Link className="ghost-button" to={`/tools/${toolId}/versions`}>
						View versions
					</Link>
					<button
						className="ghost-button"
						onClick={() => navigate("/tools")}
						type="button"
					>
						Back
					</button>
				</div>
			</header>
			<div className="banner info">
				Tool = stable registry identity. Tool Version = immutable manifest
				snapshot. Runtime Binding = mapping from the active tool version to the
				existing job system.
			</div>
			<div className="banner info">
				Registry enable/disable is currently administrative only. It does not
				yet change direct job APIs, existing jobs or worker execution. That
				integration belongs to Tool Binding V1.
			</div>
			{detail.error ? <div className="banner error">{detail.error}</div> : null}
			{actionError ? <div className="banner error">{actionError}</div> : null}
			{message ? <div className="banner info">{message}</div> : null}
			{detail.loading && !tool ? (
				<div className="empty-state">Loading tool detail…</div>
			) : null}
			{tool ? (
				<div className="stack">
					<div className="detail-grid">
						<div className="panel">
							<h3>Tool</h3>
							<div className="description-list">
								<div>
									<strong>Stable tool identity</strong>
									<span>{tool.tool_id}</span>
								</div>
								<div>
									<strong>Name</strong>
									<span>{tool.name}</span>
								</div>
								<div>
									<strong>Description</strong>
									<span>{tool.description}</span>
								</div>
								<div>
									<strong>Enabled state</strong>
									<span
										className="status-chip"
										data-tone={tool.enabled ? "online" : "disabled"}
									>
										{tool.enabled ? "enabled" : "disabled"}
									</span>
								</div>
								<div>
									<strong>Created</strong>
									<span>{formatDateTime(tool.created_at)}</span>
								</div>
							</div>
							<div className="inline-actions section-spacing">
								{tool.enabled ? (
									<button
										className="ghost-button"
										disabled={pendingAction !== ""}
										onClick={() => void runMutation("disable")}
										type="button"
									>
										{pendingAction === "disable"
											? "Disabling…"
											: "Disable tool"}
									</button>
								) : (
									<button
										className="button"
										disabled={pendingAction !== ""}
										onClick={() => void runMutation("enable")}
										type="button"
									>
										{pendingAction === "enable" ? "Enabling…" : "Enable tool"}
									</button>
								)}
							</div>
						</div>
						<div className="panel">
							<h3>Active version</h3>
							<div className="description-list">
								<div>
									<strong>Semantic version</strong>
									<span>{tool.active_version}</span>
								</div>
								<div>
									<strong>Immutable manifest hash</strong>
									<span>{tool.immutable_manifest_hash}</span>
								</div>
								<div>
									<strong>Implementation version</strong>
									<span>{tool.implementation_version}</span>
								</div>
								<div>
									<strong>Deprecation state</strong>
									<span
										className="status-chip"
										data-tone={
											tool.deprecation_state === "active"
												? "online"
												: "degraded"
										}
									>
										{tool.deprecation_state}
									</span>
								</div>
								<div>
									<strong>Provenance</strong>
									<pre className="code-block">
										{renderJsonText(tool.provenance)}
									</pre>
								</div>
							</div>
						</div>
					</div>
					<div className="detail-grid">
						<div className="panel">
							<h3>Runtime binding</h3>
							<div className="description-list">
								<div>
									<strong>Execution location</strong>
									<span
										className="status-chip"
										data-tone={
											tool.execution_location === "control_plane"
												? "error"
												: "busy"
										}
									>
										{executionLocationLabel(tool.execution_location)}
									</span>
								</div>
								<div>
									<strong>Execution binding type</strong>
									<span>{tool.binding.binding_type}</span>
								</div>
								<div>
									<strong>Bound job type</strong>
									<span>{tool.binding.job_type}</span>
								</div>
								<div>
									<strong>Execution profile</strong>
									<span>{tool.binding.execution_profile ?? "n/a"}</span>
								</div>
								<div>
									<strong>Required worker capabilities</strong>
									<span>{formatList(tool.required_worker_capabilities)}</span>
								</div>
								<div>
									<strong>Required trust level</strong>
									<span
										className="status-chip"
										data-tone={trustTone(tool.required_trust_level)}
									>
										{tool.required_trust_level}
									</span>
								</div>
							</div>
						</div>
						<div className="panel">
							<h3>Policy</h3>
							<div className="description-list">
								<div>
									<strong>Permission scopes</strong>
									<span>{formatList(tool.permission_scopes)}</span>
								</div>
								<div>
									<strong>Risk level</strong>
									<span
										className="status-chip"
										data-tone={riskTone(tool.risk_level)}
									>
										{tool.risk_level}
									</span>
								</div>
								<div>
									<strong>Approval policy</strong>
									<span>{tool.approval_policy}</span>
								</div>
								<div>
									<strong>Timeout</strong>
									<span>{tool.timeout_seconds} seconds</span>
								</div>
								<div>
									<strong>Resource limits</strong>
									<pre className="code-block">
										{renderJsonText(tool.resource_limits)}
									</pre>
								</div>
							</div>
						</div>
					</div>
					<div className="panel">
						<h3>Schemas</h3>
						<div className="stack">
							<SchemaBlock summary="Input schema" value={tool.input_schema} />
							<SchemaBlock summary="Output schema" value={tool.output_schema} />
						</div>
					</div>
				</div>
			) : null}
		</section>
	);
}

function ToolVersionsPage({
	api,
}: { api: ReturnType<typeof useApi> }): JSX.Element {
	const { toolId = "" } = useParams();
	const navigate = useNavigate();
	const [refreshKey, setRefreshKey] = useState(0);
	const [message, setMessage] = useState("");
	const [actionError, setActionError] = useState("");
	const [pendingVersion, setPendingVersion] = useState("");
	const versions = usePollingData(
		() =>
			api.request<ToolVersionListResponse>(
				`/api/v1/operator/tools/${toolId}/versions`,
			),
		[api, toolId, refreshKey],
	);

	if (!toolId) {
		return <Navigate to="/tools" replace />;
	}

	async function activateVersion(version: string): Promise<void> {
		const confirmed = window.confirm(
			`Confirm activation of version ${version} for tool ${toolId}?`,
		);
		if (!confirmed) {
			return;
		}
		setPendingVersion(version);
		setMessage("");
		setActionError("");
		try {
			const updated = await api.request<ToolDetail>(
				`/api/v1/operator/tools/${toolId}/activate-version`,
				{
					method: "POST",
					headers: { "Content-Type": "application/json" },
					body: JSON.stringify({
						version,
					} satisfies ToolActivateVersionRequest),
				},
			);
			setMessage(`Active version updated to ${updated.active_version}.`);
			setRefreshKey((current) => current + 1);
		} catch (error) {
			setActionError(
				error instanceof Error ? error.message : "Tool mutation failed.",
			);
		} finally {
			setPendingVersion("");
		}
	}

	return (
		<section className="stack">
			<header className="page-header">
				<div>
					<h1>Tool version history</h1>
					<p className="page-subtitle">
						Immutable version history for <code>{toolId}</code>.
					</p>
				</div>
				<div className="inline-actions">
					<Link className="ghost-button" to={`/tools/${toolId}`}>
						Back to detail
					</Link>
					<button
						className="ghost-button"
						onClick={() => navigate("/tools")}
						type="button"
					>
						Back to registry
					</button>
				</div>
			</header>
			<div className="banner info">
				Version history is read-only. Active-version switching is not available
				in direct execution paths yet. Registry activation only updates the
				active pointer; Tool Binding V1 will define runtime enforcement.
			</div>
			{actionError ? <div className="banner error">{actionError}</div> : null}
			{message ? <div className="banner info">{message}</div> : null}
			{versions.error ? (
				<div className="banner error">{versions.error}</div>
			) : null}
			{versions.loading && !versions.data ? (
				<div className="empty-state">Loading tool versions…</div>
			) : null}
			{versions.data?.items.length === 0 ? (
				<div className="empty-state">No tool versions found.</div>
			) : null}
			{versions.data?.items.length ? (
				<div className="stack">
					{versions.data.items.map((version) => (
						<div
							className="panel"
							key={`${version.tool_id}:${version.version}`}
						>
							<div className="page-header">
								<div>
									<h3>{version.name}</h3>
									<p className="page-subtitle">
										{version.version} · {version.description}
									</p>
								</div>
								<div className="inline-actions">
									<span
										className="status-chip"
										data-tone={version.is_active ? "online" : "disabled"}
									>
										{version.is_active ? "active" : "inactive"}
									</span>
									<span
										className="status-chip"
										data-tone={version.enabled ? "online" : "disabled"}
									>
										{version.enabled ? "enabled" : "disabled"}
									</span>
									<span
										className="status-chip"
										data-tone={
											version.deprecation_state === "active"
												? "online"
												: "degraded"
										}
									>
										{version.deprecation_state}
									</span>
								</div>
							</div>
							<div className="detail-grid">
								<div className="description-list">
									<div>
										<strong>Manifest hash</strong>
										<span>{version.immutable_manifest_hash}</span>
									</div>
									<div>
										<strong>Created timestamp</strong>
										<span>{formatDateTime(version.created_at)}</span>
									</div>
									<div>
										<strong>Implementation version</strong>
										<span>{version.implementation_version}</span>
									</div>
									<div>
										<strong>Provenance</strong>
										<pre className="code-block">
											{renderJsonText(version.provenance)}
										</pre>
									</div>
								</div>
								<div className="description-list">
									<div>
										<strong>Risk level</strong>
										<span
											className="status-chip"
											data-tone={riskTone(version.risk_level)}
										>
											{version.risk_level}
										</span>
									</div>
									<div>
										<strong>Execution location</strong>
										<span
											className="status-chip"
											data-tone={
												version.execution_location === "control_plane"
													? "error"
													: "busy"
											}
										>
											{executionLocationLabel(version.execution_location)}
										</span>
									</div>
									<div>
										<strong>Runtime binding</strong>
										<span>{bindingSummary(version.binding)}</span>
									</div>
									<div>
										<strong>Required capabilities</strong>
										<span>
											{formatList(version.required_worker_capabilities)}
										</span>
									</div>
									<div>
										<strong>Required trust level</strong>
										<span
											className="status-chip"
											data-tone={trustTone(version.required_trust_level)}
										>
											{version.required_trust_level}
										</span>
									</div>
									<div>
										<strong>Version control</strong>
										{version.is_active ? (
											<span className="meta">Already active</span>
										) : (
											<button
												className="ghost-button"
												disabled={pendingVersion !== ""}
												onClick={() => void activateVersion(version.version)}
												type="button"
											>
												{pendingVersion === version.version
													? "Activating…"
													: "Activate version"}
											</button>
										)}
									</div>
								</div>
							</div>
						</div>
					))}
				</div>
			) : null}
		</section>
	);
}

function SummaryTable({
	values,
}: { values: Record<string, number> }): JSX.Element {
	return (
		<table className="data-table">
			<tbody>
				{Object.entries(values).map(([key, value]) => (
					<tr key={key}>
						<td>{key}</td>
						<td>{value}</td>
					</tr>
				))}
			</tbody>
		</table>
	);
}

function Panel({
	title,
	children,
}: {
	title: string;
	children: JSX.Element | JSX.Element[] | string | null;
}): JSX.Element {
	return (
		<div className="panel">
			<h3>{title}</h3>
			{children}
		</div>
	);
}

export function OperatorWebApp(): JSX.Element {
	const [token, setToken] = useSessionToken();
	const api = useApi(token, () => setToken(null));

	return (
		<Routes>
			<Route path="/login" element={<LoginPage setToken={setToken} />} />
			<Route element={<RequireAuth token={token} />}>
				<Route
					element={<Layout clearToken={() => setToken(null)} token={token} />}
				>
					<Route index element={<Navigate replace to="/dashboard" />} />
					<Route path="/dashboard" element={<DashboardPage api={api} />} />
					<Route path="/workers" element={<WorkersPage api={api} />} />
					<Route
						path="/workers/:workerId"
						element={<WorkerDetailPage api={api} />}
					/>
					<Route path="/pairings" element={<PairingsPage api={api} />} />
					<Route path="/jobs" element={<JobsPage api={api} />} />
					<Route path="/jobs/:jobId" element={<JobDetailPage api={api} />} />
					<Route path="/tools" element={<ToolsPage api={api} />} />
					<Route path="/tools/:toolId" element={<ToolDetailPage api={api} />} />
					<Route
						path="/tools/:toolId/versions"
						element={<ToolVersionsPage api={api} />}
					/>
					<Route path="/skills" element={<SkillsPage api={api} />} />
					<Route
						path="/skills/:skillId"
						element={<SkillDetailPage api={api} />}
					/>
					<Route
						path="/skills/:skillId/versions"
						element={<SkillVersionsPage api={api} />}
					/>
				</Route>
			</Route>
			<Route path="*" element={<Navigate replace to="/dashboard" />} />
		</Routes>
	);
}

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
type TrustLevel = "standard" | "high";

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
				</Route>
			</Route>
			<Route path="*" element={<Navigate replace to="/dashboard" />} />
		</Routes>
	);
}

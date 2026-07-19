import {
	type Dispatch,
	type ReactNode,
	type SetStateAction,
	useEffect,
	useMemo,
	useRef,
	useState,
} from "react";

import { type DesktopUiClient, createDefaultClient } from "./bridge-client";
import {
	type BridgeIssue,
	type DesktopAggregateStatus,
	type DesktopLifecycleOperation,
	type DesktopLifecycleResult,
	type DiagnosticCheckResult,
	type SchemaCompatibilityError,
	type UiCommandError,
	isSchemaCompatibilityError,
} from "./bridge-types";

const VISIBLE_POLL_INTERVAL_MS = 5_000;
const HIDDEN_POLL_INTERVAL_MS = 20_000;

type LoadState =
	| { kind: "idle" }
	| { kind: "loading" }
	| { kind: "ready" }
	| { kind: "unsupported"; error: SchemaCompatibilityError }
	| { kind: "error"; error: UiCommandError };

type MutationState =
	| { kind: "idle" }
	| { kind: "running"; operation: DesktopLifecycleOperation }
	| {
			kind: "done";
			operation: DesktopLifecycleOperation;
			ok: boolean;
			detail: string;
	  };

export function WorkerAgentDesktopApp({
	client = createDefaultClient(),
}: {
	client?: DesktopUiClient;
}): JSX.Element {
	const [loadState, setLoadState] = useState<LoadState>({ kind: "idle" });
	const [status, setStatus] = useState<DesktopAggregateStatus | null>(null);
	const [lastGoodStatus, setLastGoodStatus] =
		useState<DesktopAggregateStatus | null>(null);
	const [stale, setStale] = useState(false);
	const [refreshing, setRefreshing] = useState(false);
	const [mutationState, setMutationState] = useState<MutationState>({
		kind: "idle",
	});
	const [lastRefreshAttemptAt, setLastRefreshAttemptAt] = useState<
		string | null
	>(null);
	const [detailsExpanded, setDetailsExpanded] = useState<
		Record<string, boolean>
	>({});
	const requestInFlightRef = useRef(false);
	const mountedRef = useRef(true);

	useEffect(() => {
		mountedRef.current = true;
		void refreshStatus({ preserveLastValidOnError: true, isInitial: true });
		return () => {
			mountedRef.current = false;
		};
	}, []);

	useEffect(() => {
		let timer: number | undefined;

		const schedule = () => {
			const interval =
				document.visibilityState === "hidden"
					? HIDDEN_POLL_INTERVAL_MS
					: VISIBLE_POLL_INTERVAL_MS;
			timer = window.setTimeout(async () => {
				await refreshStatus({
					preserveLastValidOnError: true,
					isInitial: false,
				});
				schedule();
			}, interval);
		};

		const onVisibilityChange = () => {
			if (timer !== undefined) {
				window.clearTimeout(timer);
			}
			schedule();
		};

		schedule();
		document.addEventListener("visibilitychange", onVisibilityChange);
		return () => {
			if (timer !== undefined) {
				window.clearTimeout(timer);
			}
			document.removeEventListener("visibilitychange", onVisibilityChange);
		};
	}, []);

	const groupedDiagnostics = useMemo(
		() => groupDiagnostics(status?.diagnostics ?? []),
		[status],
	);
	const visibleStatus = status ?? lastGoodStatus;
	const isMutating = mutationState.kind === "running";

	async function refreshStatus({
		preserveLastValidOnError,
		isInitial,
	}: {
		preserveLastValidOnError: boolean;
		isInitial: boolean;
	}): Promise<void> {
		if (requestInFlightRef.current) {
			return;
		}
		requestInFlightRef.current = true;
		setRefreshing(true);
		setLastRefreshAttemptAt(new Date().toISOString());
		if (isInitial && !lastGoodStatus) {
			setLoadState({ kind: "loading" });
		}
		try {
			const result = await client.getStatus();
			if (!mountedRef.current) {
				return;
			}
			if (isSchemaCompatibilityError(result)) {
				setLoadState({ kind: "unsupported", error: result });
				setStale(false);
				return;
			}
			setStatus(result);
			setLastGoodStatus(result);
			setLoadState({ kind: "ready" });
			setStale(false);
		} catch (error) {
			if (!mountedRef.current) {
				return;
			}
			if (preserveLastValidOnError && lastGoodStatus) {
				setStale(true);
				setStatus(lastGoodStatus);
				setLoadState({ kind: "ready" });
			} else {
				setLoadState({ kind: "error", error: normalizeClientError(error) });
			}
		} finally {
			requestInFlightRef.current = false;
			if (mountedRef.current) {
				setRefreshing(false);
			}
		}
	}

	async function runOperation(
		operation: DesktopLifecycleOperation,
		action: () => Promise<DesktopLifecycleResult>,
	): Promise<void> {
		if (isMutating) {
			return;
		}
		setMutationState({ kind: "running", operation });
		try {
			const result = await action();
			if (result.status_schema_error) {
				setLoadState({
					kind: "unsupported",
					error: result.status_schema_error,
				});
				setMutationState({
					kind: "done",
					operation,
					ok: false,
					detail: "The bridge returned an unsupported schema version.",
				});
				return;
			}
			const nextStatus = result.status;
			if (nextStatus) {
				setStatus(nextStatus);
				setLastGoodStatus(nextStatus);
				setStale(false);
			}
			setMutationState({
				kind: "done",
				operation,
				ok: result.ok,
				detail: result.detail,
			});
			if (result.ok) {
				await refreshStatus({
					preserveLastValidOnError: true,
					isInitial: false,
				});
			}
		} catch (error) {
			const uiError = normalizeClientError(error);
			setMutationState({
				kind: "done",
				operation,
				ok: false,
				detail: uiError.message,
			});
		}
	}

	async function copyDiagnosticsReport(): Promise<void> {
		if (!visibleStatus) {
			return;
		}
		const report = buildDiagnosticsReport(visibleStatus);
		await navigator.clipboard.writeText(report);
		setMutationState({
			kind: "done",
			operation: "run_diagnostics",
			ok: true,
			detail: "Redacted diagnostics report copied.",
		});
	}

	if (loadState.kind === "loading" && !visibleStatus) {
		return (
			<main className="shell">
				<p className="empty">Loading desktop status…</p>
			</main>
		);
	}

	if (loadState.kind === "unsupported") {
		return (
			<main className="shell">
				<section className="panel">
					<h1>Worker Agent Desktop</h1>
					<p className="state-banner state-degraded">
						Unsupported bridge schema
					</p>
					<p>
						Bridge schema version {loadState.error.schemaVersion} is not
						supported by this UI. Supported versions:{" "}
						{loadState.error.supportedVersions.join(", ")}.
					</p>
					{loadState.error.bridgeVersion ? (
						<p>Bridge version: {loadState.error.bridgeVersion}</p>
					) : null}
				</section>
			</main>
		);
	}

	if (loadState.kind === "error" && !visibleStatus) {
		return (
			<main className="shell">
				<section className="panel">
					<h1>Worker Agent Desktop</h1>
					<p className="state-banner state-unreachable">
						{loadState.error.message}
					</p>
					{loadState.error.technical_detail ? (
						<details>
							<summary>Technical details</summary>
							<pre>{loadState.error.technical_detail}</pre>
						</details>
					) : null}
					<button
						type="button"
						onClick={() =>
							void refreshStatus({
								preserveLastValidOnError: false,
								isInitial: true,
							})
						}
					>
						Retry
					</button>
				</section>
			</main>
		);
	}

	if (!visibleStatus) {
		return (
			<main className="shell">
				<p className="empty">No desktop status available.</p>
			</main>
		);
	}

	const bridgeIssues = filterBridgeIssues(visibleStatus);
	const profileSummary = visibleStatus.profile;
	const legacyConfigurationWarning = visibleStatus.warnings.find(
		(issue) => issue.code === "LEGACY_CONFIGURATION_DETECTED",
	);
	const canStart = !isMutating && visibleStatus.overall_state === "stopped";
	const canStop =
		!isMutating &&
		visibleStatus.launch_agent.state === "running" &&
		visibleStatus.overall_state !== "stopped";
	const canRestart =
		!isMutating &&
		visibleStatus.launch_agent.state === "running" &&
		visibleStatus.overall_state !== "stopped";

	return (
		<main className="shell">
			<header className="topbar panel">
				<div>
					<p className="eyebrow">Worker Agent Desktop</p>
					<h1>Dashboard</h1>
					<div className="header-line">
						<span
							className={`state-banner state-${visibleStatus.overall_state}`}
						>
							{labelize(visibleStatus.overall_state)}
						</span>
						{visibleStatus.maintenance_reason ? (
							<span className="maintenance-pill">
								Reason: {labelize(visibleStatus.maintenance_reason)}
							</span>
						) : null}
						{stale ? <span className="stale-pill">Data is stale</span> : null}
					</div>
					<p className="muted">
						Last refreshed {formatDateTime(visibleStatus.generated_at)}
						{lastRefreshAttemptAt
							? ` · last attempt ${formatDateTime(lastRefreshAttemptAt)}`
							: ""}
					</p>
				</div>
				<div className="header-actions">
					<button
						type="button"
						onClick={() =>
							void refreshStatus({
								preserveLastValidOnError: true,
								isInitial: false,
							})
						}
						disabled={refreshing}
					>
						Refresh
					</button>
				</div>
			</header>

			<section className="status-grid">
				<Panel title="Lifecycle Controls">
					<div className="button-row">
						<button
							type="button"
							disabled={!canStart}
							onClick={() =>
								void runOperation("start", () => client.startWorker())
							}
							data-primary={
								visibleStatus.overall_state === "stopped" ? "true" : "false"
							}
						>
							Start
						</button>
						<button
							type="button"
							disabled={!canStop}
							onClick={() =>
								void runOperation("stop", () => client.stopWorker())
							}
						>
							Stop
						</button>
						<button
							type="button"
							disabled={!canRestart}
							onClick={() =>
								void runOperation("restart", () => client.restartWorker())
							}
						>
							Restart
						</button>
						<button
							type="button"
							disabled={isMutating}
							onClick={() =>
								void runOperation("run_diagnostics", () =>
									client.runDiagnostics(),
								)
							}
						>
							Run diagnostics
						</button>
					</div>
					<p className="muted">
						{mutationState.kind === "running"
							? `${labelize(mutationState.operation)} in progress…`
							: mutationState.kind === "done"
								? mutationState.detail
								: lifecycleSummary(visibleStatus)}
					</p>
				</Panel>

				<Panel title="Worker Status">
					<StatusRows
						rows={[
							[
								"Display name",
								visibleStatus.worker.display_name ?? "Unavailable",
							],
							[
								"Worker ID",
								renderIdentifier(visibleStatus.worker.worker_id, "worker-id"),
							],
							["State", labelize(visibleStatus.worker.state)],
							[
								"Heartbeat freshness",
								labelize(visibleStatus.worker.heartbeat.freshness),
							],
							[
								"Heartbeat age",
								formatAge(visibleStatus.worker.heartbeat.age_seconds),
							],
							[
								"Last heartbeat",
								formatOptionalDateTime(visibleStatus.worker.last_heartbeat_at),
							],
						]}
					/>
				</Panel>

				<Panel title="Core Connection">
					<StatusRows
						rows={[
							["State", labelize(visibleStatus.core.state)],
							[
								"Checked URL",
								renderLinkValue(
									visibleStatus.core.checked_url || null,
									"core-url",
								),
							],
							["Checked at", formatDateTime(visibleStatus.core.checked_at)],
							["Safe error", visibleStatus.core.error_message ?? "None"],
						]}
					/>
				</Panel>

				<Panel title="LaunchAgent Status">
					<StatusRows
						rows={[
							["State", labelize(visibleStatus.launch_agent.state)],
							["Loaded", formatBoolean(visibleStatus.launch_agent.loaded)],
							[
								"Selected profile",
								renderIdentifier(
									visibleStatus.launch_agent.selected_profile_id,
									"launch-agent-selected-profile",
								),
							],
							[
								"Supervisor PID",
								formatNumber(visibleStatus.launch_agent.supervisor_pid),
							],
							[
								"Config version",
								formatNumber(visibleStatus.launch_agent.config_version),
							],
							[
								"Validation errors",
								visibleStatus.launch_agent.validation_errors.length
									? visibleStatus.launch_agent.validation_errors.join(", ")
									: "None",
							],
						]}
					/>
				</Panel>
			</section>

			<section className="detail-grid">
				<Panel title="Supervisor Status" className="panel-supervisor">
					<StatusRows
						rows={[
							["State", labelize(visibleStatus.supervisor.state)],
							[
								"Selected profile",
								renderIdentifier(
									visibleStatus.supervisor.selected_profile_id,
									"supervisor-selected-profile",
								),
							],
							[
								"Worker ID",
								renderIdentifier(
									visibleStatus.supervisor.worker_id,
									"supervisor-worker-id",
								),
							],
							[
								"Process PID",
								formatNumber(visibleStatus.supervisor.process.pid),
							],
							[
								"Start time",
								formatOptionalDateTime(
									visibleStatus.supervisor.process.started_at,
								),
							],
							[
								"Last exit",
								formatOptionalDateTime(
									visibleStatus.supervisor.process.last_exit_at,
								),
							],
							[
								"Last exit code",
								formatNumber(visibleStatus.supervisor.process.last_exit_code),
							],
							[
								"Restart count",
								String(visibleStatus.supervisor.process.restart_count),
							],
							[
								"Next restart",
								formatOptionalDateTime(
									visibleStatus.supervisor.process.next_restart_at,
								),
							],
							[
								"Last error",
								visibleStatus.supervisor.last_error_code ?? "None",
							],
						]}
					/>
					{visibleStatus.supervisor.error_code ||
					visibleStatus.supervisor.error_message ? (
						<ExpandableIssue
							summary="Supervisor technical details"
							expanded={Boolean(detailsExpanded.supervisor)}
							onToggle={() =>
								setDetailsExpanded((current) => ({
									...current,
									supervisor: !current.supervisor,
								}))
							}
						>
							<p>{visibleStatus.supervisor.error_code ?? "UNKNOWN"}</p>
							<p>
								{visibleStatus.supervisor.error_message ??
									"No safe details provided."}
							</p>
						</ExpandableIssue>
					) : null}
				</Panel>

				<Panel title="Profile Summary" className="panel-profile">
					<StatusRows
						rows={[
							[
								"Profile ID",
								renderIdentifier(
									profileSummary?.profile_id ?? null,
									"profile-id",
								),
							],
							["Display name", profileSummary?.display_name ?? "Unavailable"],
							[
								"Core URL",
								renderLinkValue(
									profileSummary?.core_url ?? null,
									"profile-url",
								),
							],
							[
								"Worker ID",
								renderIdentifier(
									profileSummary?.worker_id ?? null,
									"profile-id",
								),
							],
							[
								"Credential backend",
								profileSummary?.credential_store_backend ?? "Unavailable",
							],
							["Agent version", profileSummary?.agent_version ?? "Unavailable"],
							[
								"Saved at",
								formatOptionalDateTime(profileSummary?.saved_at ?? null),
							],
						]}
					/>
					{legacyConfigurationWarning ? (
						<div className="notice notice-warn">
							<strong>Legacy configuration detected</strong>
							<p>{legacyConfigurationWarning.message}</p>
						</div>
					) : null}
					<h3 className="subheading">Runtime configuration</h3>
					<ul className="compact-list">
						{safeRuntimeConfigurationEntries(
							profileSummary?.runtime_configuration,
						).map(([key, value]) => (
							<li key={key}>
								<strong>{key}</strong>
								<span>{String(value)}</span>
							</li>
						))}
						{safeRuntimeConfigurationEntries(
							profileSummary?.runtime_configuration,
						).length === 0 ? (
							<li>No safe runtime values.</li>
						) : null}
					</ul>
				</Panel>
			</section>

			<section className="full-width-stack">
				<Panel title="Diagnostics">
					<div className="button-row diagnostics-actions">
						<button type="button" onClick={() => void copyDiagnosticsReport()}>
							Copy redacted report
						</button>
					</div>
					{groupedDiagnostics.map(([severity, items]) => (
						<div key={severity} className="diagnostic-group">
							<h3 className="subheading">{severity.toUpperCase()}</h3>
							<ul className="diagnostic-list">
								{items.map((item) => (
									<li key={item.check_id}>
										<div className="diagnostic-line">
											<strong>{diagnosticDisplayName(item)}</strong>
											<span>{item.short_summary}</span>
										</div>
										<div className="muted diagnostic-meta">
											<span>{item.user_facing_status}</span>
											<span>{formatDateTime(item.checked_at)}</span>
										</div>
									</li>
								))}
							</ul>
						</div>
					))}
					{visibleStatus.diagnostics.length === 0 ? (
						<p className="muted">No diagnostics available.</p>
					) : null}
				</Panel>

				<Panel title="Recent Activity">
					<div className="activity-grid">
						<div>
							<h3 className="subheading">Recent events</h3>
							{visibleStatus.supervisor.recent_events.length === 0 ? (
								<p className="muted">No recent events.</p>
							) : (
								<ul className="activity-list">
									{visibleStatus.supervisor.recent_events.map((item) => {
										const event = parseSupervisorEvent(item);
										return (
											<li key={item}>
												<strong>{event.title}</strong>
												{event.detail ? <span>{event.detail}</span> : null}
												{event.timestamp ? (
													<span className="muted">
														{formatDateTime(event.timestamp)}
													</span>
												) : null}
											</li>
										);
									})}
								</ul>
							)}
						</div>
						<div>
							<div className="subheading-row">
								<h3 className="subheading">Recent logs</h3>
								<button
									type="button"
									onClick={() =>
										void copyToClipboard(
											visibleStatus.supervisor.recent_logs.join("\n"),
											setMutationState,
										)
									}
								>
									Copy logs
								</button>
							</div>
							{visibleStatus.supervisor.recent_logs.length === 0 ? (
								<p className="muted">No recent logs.</p>
							) : (
								<div className="log-block">
									{visibleStatus.supervisor.recent_logs.map((item) => (
										<pre key={item}>{item}</pre>
									))}
								</div>
							)}
						</div>
					</div>
				</Panel>

				<Panel title="Bridge Issues">
					{bridgeIssues.length === 0 ? (
						<p className="muted">No current warnings or errors.</p>
					) : null}
					<ul className="issue-list">
						{bridgeIssues.map((issue, index) => (
							<li
								key={`${issue.code}-${index}`}
								className={`issue-${issue.severity}`}
							>
								<div className="issue-line">
									<strong>{issue.component}</strong>
									<span>{issue.code}</span>
								</div>
								<p>{issue.message}</p>
							</li>
						))}
					</ul>
				</Panel>
			</section>
		</main>
	);
}

function Panel({
	title,
	children,
	className,
}: {
	title: string;
	children: ReactNode;
	className?: string;
}): JSX.Element {
	return (
		<section className={className ? `panel ${className}` : "panel"}>
			<h2>{title}</h2>
			{children}
		</section>
	);
}

function StatusRows({
	rows,
}: { rows: Array<[string, ReactNode]> }): JSX.Element {
	return (
		<dl className="status-rows">
			{rows.map(([label, value]) => (
				<div key={label}>
					<dt>{label}</dt>
					<dd>{value}</dd>
				</div>
			))}
		</dl>
	);
}

function ExpandableIssue({
	summary,
	expanded,
	onToggle,
	children,
}: {
	summary: string;
	expanded: boolean;
	onToggle: () => void;
	children: ReactNode;
}): JSX.Element {
	return (
		<details open={expanded} onToggle={onToggle}>
			<summary>{summary}</summary>
			<div className="technical-details">{children}</div>
		</details>
	);
}

function groupDiagnostics(
	diagnostics: DiagnosticCheckResult[],
): Array<[string, DiagnosticCheckResult[]]> {
	const groups = new Map<string, DiagnosticCheckResult[]>();
	for (const item of diagnostics) {
		const key =
			item.severity === "blocking" || item.severity === "error"
				? "fail"
				: item.severity === "warning"
					? "warn"
					: "pass";
		groups.set(key, [...(groups.get(key) ?? []), item]);
	}
	return Array.from(groups.entries());
}

function normalizeClientError(error: unknown): UiCommandError {
	if (
		error &&
		typeof error === "object" &&
		"code" in error &&
		"message" in error
	) {
		return error as UiCommandError;
	}
	return {
		code: "UNKNOWN_UI_ERROR",
		message:
			error instanceof Error ? error.message : "The desktop action failed.",
	};
}

function labelize(value: string): string {
	return value.split("_").join(" ");
}

function formatBoolean(value: boolean): string {
	return value ? "Yes" : "No";
}

function formatNumber(value: number | null): string {
	return value === null ? "Unavailable" : String(value);
}

function formatDateTime(value: string): string {
	return new Date(value).toLocaleString();
}

function formatOptionalDateTime(value: string | null): string {
	return value ? formatDateTime(value) : "Unavailable";
}

function formatAge(value: number | null): string {
	return value === null ? "Unavailable" : `${value}s`;
}

function safeRuntimeConfigurationEntries(
	value: Record<string, unknown> | null | undefined,
): Array<[string, unknown]> {
	if (!value) {
		return [];
	}
	return Object.entries(value).filter(([key]) => !isSensitiveKey(key));
}

function isSensitiveKey(key: string): boolean {
	const lowered = key.toLowerCase();
	return (
		lowered.includes("secret") ||
		lowered.includes("token") ||
		lowered.includes("password") ||
		lowered.includes("credential") ||
		lowered.includes("keychain")
	);
}

function buildDiagnosticsReport(status: DesktopAggregateStatus): string {
	const issues = [...status.errors, ...status.warnings]
		.map(
			(issue: BridgeIssue) =>
				`- [${issue.severity}] ${issue.component} ${issue.code}: ${issue.message}`,
		)
		.join("\n");
	const diagnostics = status.diagnostics
		.map(
			(item) =>
				`- [${item.severity}] ${item.display_name}: ${item.short_summary} (${item.user_facing_status})`,
		)
		.join("\n");
	return [
		"Worker Agent Desktop Diagnostics",
		`Generated at: ${status.generated_at}`,
		`Overall state: ${status.overall_state}`,
		status.maintenance_reason
			? `Maintenance reason: ${status.maintenance_reason}`
			: null,
		"",
		"Issues:",
		issues || "- none",
		"",
		"Diagnostics:",
		diagnostics || "- none",
	]
		.filter(Boolean)
		.join("\n");
}

function lifecycleSummary(status: DesktopAggregateStatus): string {
	if (status.overall_state === "healthy") {
		return "Worker is running and ready.";
	}
	if (status.overall_state === "stopped") {
		return "Worker is stopped. Start it to resume polling and job execution.";
	}
	if (
		status.overall_state === "pairing_required" ||
		status.overall_state === "profile_selection_required"
	) {
		return "Select or configure a worker profile before running lifecycle actions.";
	}
	if (status.overall_state === "maintenance") {
		return "Worker is in maintenance mode.";
	}
	return "Lifecycle operations use the existing desktop bridge boundary.";
}

function filterBridgeIssues(status: DesktopAggregateStatus): BridgeIssue[] {
	return [...status.errors, ...status.warnings].filter((issue) => {
		if (issue.component === "diagnostics") {
			return false;
		}
		if (
			issue.component === "profile" &&
			issue.code === "LEGACY_CONFIGURATION_DETECTED"
		) {
			return false;
		}
		return true;
	});
}

function diagnosticDisplayName(item: DiagnosticCheckResult): string {
	if (item.check_id === "architecture") {
		return "Rosetta translation";
	}
	if (item.check_id === "metal") {
		return "Metal acceleration";
	}
	if (item.check_id === "sandbox_image") {
		return "Sandbox image";
	}
	if (item.check_id === "tailscale") {
		return "Tailscale";
	}
	return item.display_name;
}

function parseSupervisorEvent(value: string): {
	title: string;
	detail: string | null;
	timestamp: string | null;
} {
	try {
		const parsed = JSON.parse(value) as Record<string, unknown>;
		const eventType =
			typeof parsed.event_type === "string" ? parsed.event_type : "";
		const detail = extractSupervisorEventDetail(parsed);
		const timestamp =
			typeof parsed.observed_at === "string"
				? parsed.observed_at
				: typeof parsed.timestamp === "string"
					? parsed.timestamp
					: null;
		const title = supervisorEventTitle(eventType);
		return { title, detail, timestamp };
	} catch {
		return { title: value, detail: null, timestamp: null };
	}
}

function extractSupervisorEventDetail(
	parsed: Record<string, unknown>,
): string | null {
	if (typeof parsed.detail === "string") {
		return parsed.detail;
	}
	for (const [key, value] of Object.entries(parsed)) {
		if (key === "event_type" || key === "observed_at" || key === "timestamp") {
			continue;
		}
		if (typeof value === "string" || typeof value === "number") {
			return `${labelize(key)}: ${String(value)}`;
		}
	}
	return null;
}

function supervisorEventTitle(eventType: string): string {
	switch (eventType) {
		case "supervisor_start_requested":
			return "Supervisor start requested";
		case "worker_process_spawned":
			return "Worker process spawned";
		case "worker_ready":
			return "Worker ready";
		default:
			return labelize(eventType || "event");
	}
}

function renderIdentifier(
	value: string | null,
	id: string,
): JSX.Element | string {
	if (!value) {
		return "Unavailable";
	}
	return (
		<span className="inline-value">
			<code title={value}>{shortenIdentifier(value)}</code>
			<button
				type="button"
				aria-label={`Copy ${id}`}
				onClick={() => void copyToClipboard(value)}
			>
				Copy
			</button>
		</span>
	);
}

function renderLinkValue(
	value: string | null,
	id: string,
): JSX.Element | string {
	if (!value) {
		return "Unavailable";
	}
	return (
		<span className="inline-value">
			<a href={value} target="_blank" rel="noreferrer" title={value}>
				{shortenUrl(value)}
			</a>
			<button
				type="button"
				aria-label={`Copy ${id}`}
				onClick={() => void copyToClipboard(value)}
			>
				Copy
			</button>
		</span>
	);
}

function shortenIdentifier(value: string): string {
	if (value.length <= 18) {
		return value;
	}
	return `${value.slice(0, 8)}…${value.slice(-12)}`;
}

function shortenUrl(value: string): string {
	if (value.length <= 42) {
		return value;
	}
	return `${value.slice(0, 30)}…${value.slice(-10)}`;
}

async function copyToClipboard(
	value: string,
	setter?: Dispatch<SetStateAction<MutationState>>,
): Promise<void> {
	await navigator.clipboard.writeText(value);
	if (setter) {
		setter({
			kind: "done",
			operation: "run_diagnostics",
			ok: true,
			detail: "Copied to clipboard.",
		});
	}
}

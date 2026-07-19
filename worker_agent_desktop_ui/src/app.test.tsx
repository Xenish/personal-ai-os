import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { WorkerAgentDesktopApp } from "./app";
import type { DesktopUiClient } from "./bridge-client";
import type {
	DesktopAggregateStatus,
	DesktopLifecycleResult,
} from "./bridge-types";

function buildStatus(
	overrides: Partial<DesktopAggregateStatus> = {},
): DesktopAggregateStatus {
	return {
		schema_version: 1,
		bridge_version: "1.0.0",
		overall_state: "healthy",
		maintenance_reason: null,
		profile: {
			profile_id: "macbook-air-3",
			display_name: "MacBook Air 3",
			core_url: "http://127.0.0.1:8000",
			worker_id: "worker-123",
			credential_store_backend: "keychain",
			agent_version: "1.2.3",
			saved_at: "2026-07-18T10:00:00Z",
			runtime_configuration: {
				worker_heartbeat_interval_seconds: 15,
			},
		},
		launch_agent: {
			state: "running",
			loaded: true,
			selected_profile_id: "macbook-air-3",
			supervisor_pid: 321,
			config_version: 1,
			validation_errors: [],
			error_code: null,
			error_message: null,
		},
		supervisor: {
			state: "running",
			selected_profile_id: "macbook-air-3",
			worker_id: "worker-123",
			process: {
				pid: 222,
				started_at: "2026-07-18T10:01:00Z",
				last_exit_at: null,
				last_exit_code: null,
				agent_version: "1.2.3",
				restart_count: 1,
				next_restart_at: null,
			},
			last_error_code: null,
			recent_events: ["event one"],
			recent_logs: ["log one"],
			error_code: null,
			error_message: null,
		},
		worker: {
			state: "online",
			worker_id: "worker-123",
			display_name: "MacBook Air 3",
			approved_capabilities: ["docker"],
			effective_capabilities: ["docker"],
			allowed_job_types: ["echo"],
			max_concurrent_jobs: 1,
			last_heartbeat_at: "2026-07-18T10:02:00Z",
			heartbeat: {
				last_successful_heartbeat_at: "2026-07-18T10:02:00Z",
				age_seconds: 5,
				freshness: "fresh",
			},
			error_code: null,
			error_message: null,
		},
		core: {
			state: "connected",
			checked_at: "2026-07-18T10:02:01Z",
			checked_url: "http://127.0.0.1:8000",
			error_code: null,
			error_message: null,
		},
		diagnostics: [
			{
				check_id: "core",
				category: "network",
				display_name: "Core URL",
				status: "installed",
				severity: "info",
				required: true,
				user_facing_status: "ok",
				short_summary: "Core reachable.",
				observed_value: null,
				expected_value: null,
				version: null,
				detector_version: "v1",
				checked_at: "2026-07-18T10:02:02Z",
				remediation_code: null,
				remediation_hint: null,
				capability_ids: [],
				metadata: {},
			},
		],
		errors: [],
		warnings: [],
		generated_at: "2026-07-18T10:02:03Z",
		...overrides,
	};
}

function buildLifecycleResult(
	status: DesktopAggregateStatus,
	overrides: Partial<DesktopLifecycleResult> = {},
): DesktopLifecycleResult {
	return {
		operation: "start",
		ok: true,
		detail: "Done",
		status,
		errors: [],
		...overrides,
	};
}

function buildClient(
	overrides: Partial<DesktopUiClient> = {},
): DesktopUiClient {
	const status = buildStatus();
	return {
		getStatus: vi.fn(async () => status),
		startWorker: vi.fn(async () =>
			buildLifecycleResult(status, { operation: "start" }),
		),
		stopWorker: vi.fn(async () =>
			buildLifecycleResult(status, { operation: "stop" }),
		),
		restartWorker: vi.fn(async () =>
			buildLifecycleResult(status, { operation: "restart" }),
		),
		runDiagnostics: vi.fn(async () =>
			buildLifecycleResult(status, { operation: "run_diagnostics" }),
		),
		...overrides,
	};
}

describe("WorkerAgentDesktopApp", () => {
	it("renders healthy state", async () => {
		render(<WorkerAgentDesktopApp client={buildClient()} />);
		expect(await screen.findByText("Dashboard")).toBeInTheDocument();
		expect(
			screen.getByText("healthy", { selector: ".state-banner" }),
		).toBeInTheDocument();
		expect(
			screen.getByText("Worker is running and ready."),
		).toBeInTheDocument();
		expect(screen.getByRole("button", { name: "Start" })).toBeDisabled();
		expect(screen.getByRole("button", { name: "Stop" })).toBeEnabled();
		expect(screen.getByRole("button", { name: "Restart" })).toBeEnabled();
		expect(screen.getAllByText("MacBook Air 3").length).toBeGreaterThan(0);
	});

	it("renders degraded supervisor with fresh heartbeat", async () => {
		const status = buildStatus({
			overall_state: "degraded",
			supervisor: {
				...buildStatus().supervisor,
				state: "degraded",
				error_code: "IPC_PROTOCOL_ERROR",
				error_message: "Supervisor status temporarily unavailable.",
			},
		});
		render(
			<WorkerAgentDesktopApp
				client={buildClient({ getStatus: vi.fn(async () => status) })}
			/>,
		);
		expect(
			await screen.findByText("degraded", { selector: ".state-banner" }),
		).toBeInTheDocument();
		expect(screen.getByText("fresh", { selector: "dd" })).toBeInTheDocument();
		expect(
			screen.getByText("Supervisor technical details"),
		).toBeInTheDocument();
	});

	it("renders stopped state", async () => {
		const status = buildStatus({ overall_state: "stopped" });
		render(
			<WorkerAgentDesktopApp
				client={buildClient({ getStatus: vi.fn(async () => status) })}
			/>,
		);
		expect(
			await screen.findByText("stopped", { selector: ".state-banner" }),
		).toBeInTheDocument();
		expect(screen.getByRole("button", { name: "Start" })).toBeEnabled();
		expect(screen.getByRole("button", { name: "Start" })).toHaveAttribute(
			"data-primary",
			"true",
		);
		expect(screen.getByRole("button", { name: "Stop" })).toBeDisabled();
		expect(screen.getByRole("button", { name: "Restart" })).toBeDisabled();
	});

	it("renders pairing required state", async () => {
		const status = buildStatus({
			overall_state: "pairing_required",
			profile: null,
			core: {
				state: "pairing_required",
				checked_at: "2026-07-18T10:02:01Z",
				checked_url: "",
				error_code: "PAIRING_REQUIRED",
				error_message: "No active worker profile is configured.",
			},
		});
		render(
			<WorkerAgentDesktopApp
				client={buildClient({ getStatus: vi.fn(async () => status) })}
			/>,
		);
		expect(
			await screen.findByText("pairing required", {
				selector: ".state-banner",
			}),
		).toBeInTheDocument();
	});

	it("renders maintenance draining state", async () => {
		const status = buildStatus({
			overall_state: "maintenance",
			maintenance_reason: "draining",
		});
		render(
			<WorkerAgentDesktopApp
				client={buildClient({ getStatus: vi.fn(async () => status) })}
			/>,
		);
		expect(
			await screen.findByText("maintenance", { selector: ".state-banner" }),
		).toBeInTheDocument();
		expect(screen.getByText("Reason: draining")).toBeInTheDocument();
	});

	it("keeps diagnostics and legacy notes out of bridge issues", async () => {
		const status = buildStatus({
			errors: [
				{
					component: "bridge",
					code: "SUPERVISOR_UNAVAILABLE",
					message: "Supervisor IPC timed out.",
					severity: "error",
				},
			],
			warnings: [
				{
					component: "diagnostics",
					code: "ROSETTA_TRANSLATION_DETECTED",
					message: "Process is running under Rosetta.",
					severity: "warning",
				},
				{
					component: "profile",
					code: "LEGACY_CONFIGURATION_DETECTED",
					message: "Legacy configuration still exists on disk.",
					severity: "warning",
				},
			],
		});
		render(
			<WorkerAgentDesktopApp
				client={buildClient({ getStatus: vi.fn(async () => status) })}
			/>,
		);
		await screen.findByText("Dashboard");
		expect(
			screen.getByText("Legacy configuration detected"),
		).toBeInTheDocument();
		expect(screen.getByText("SUPERVISOR_UNAVAILABLE")).toBeInTheDocument();
		expect(
			screen.queryByText("ROSETTA_TRANSLATION_DETECTED"),
		).not.toBeInTheDocument();
		expect(
			screen.queryByText("LEGACY_CONFIGURATION_DETECTED"),
		).not.toBeInTheDocument();
	});

	it("renders structured supervisor events instead of raw json", async () => {
		const status = buildStatus({
			supervisor: {
				...buildStatus().supervisor,
				recent_events: [
					JSON.stringify({
						event_type: "worker_process_spawned",
						pid: 9876,
						observed_at: "2026-07-18T10:03:00Z",
					}),
				],
			},
		});
		render(
			<WorkerAgentDesktopApp
				client={buildClient({ getStatus: vi.fn(async () => status) })}
			/>,
		);
		await screen.findByText("Dashboard");
		expect(screen.getByText("Worker process spawned")).toBeInTheDocument();
		expect(screen.getByText("pid: 9876")).toBeInTheDocument();
		expect(
			screen.queryByText(/"event_type":"worker_process_spawned"/),
		).not.toBeInTheDocument();
	});

	it("preserves last valid status when polling fails", async () => {
		const getStatus = vi
			.fn()
			.mockResolvedValueOnce(buildStatus())
			.mockRejectedValueOnce({ code: "BRIDGE_TIMEOUT", message: "Timed out." });
		render(<WorkerAgentDesktopApp client={buildClient({ getStatus })} />);
		expect(await screen.findByText("Dashboard")).toBeInTheDocument();
		await waitFor(() =>
			expect(screen.getAllByText("MacBook Air 3").length).toBeGreaterThan(0),
		);
		await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
		await waitFor(() =>
			expect(screen.getByText("Data is stale")).toBeInTheDocument(),
		);
	});

	it("disables lifecycle buttons during mutation", async () => {
		let resolveOperation: ((value: DesktopLifecycleResult) => void) | undefined;
		const deferred = new Promise<DesktopLifecycleResult>((resolve) => {
			resolveOperation = resolve;
		});
		const startWorker = vi.fn(() => deferred);
		const client = buildClient({ startWorker });
		render(<WorkerAgentDesktopApp client={client} />);
		await screen.findByText("Dashboard");
		const button = screen.getByRole("button", { name: "Start" });
		await userEvent.click(button);
		await waitFor(() => expect(button).toBeDisabled());
		resolveOperation?.(buildLifecycleResult(buildStatus()));
	});

	it("prevents duplicate operations", async () => {
		let resolveOperation: ((value: DesktopLifecycleResult) => void) | undefined;
		const operation = new Promise<DesktopLifecycleResult>((resolve) => {
			resolveOperation = resolve;
		});
		const runDiagnostics = vi.fn(() => operation);
		const client = buildClient({ runDiagnostics });
		render(<WorkerAgentDesktopApp client={client} />);
		await screen.findByText("Dashboard");
		const button = screen.getByRole("button", { name: "Run diagnostics" });
		await userEvent.click(button);
		await userEvent.click(button);
		expect(runDiagnostics).toHaveBeenCalledTimes(1);
		resolveOperation?.(buildLifecycleResult(buildStatus()));
	});

	it("does not render sensitive runtime configuration fields", async () => {
		const baseProfile = buildStatus().profile;
		if (!baseProfile) {
			throw new Error("expected profile");
		}
		const status = buildStatus({
			profile: {
				...baseProfile,
				runtime_configuration: {
					worker_heartbeat_interval_seconds: 15,
					worker_bearer_token: "secret-token",
					credential_store_backend: "secret-backend",
				},
			},
		});
		render(
			<WorkerAgentDesktopApp
				client={buildClient({ getStatus: vi.fn(async () => status) })}
			/>,
		);
		await screen.findByText("Dashboard");
		expect(screen.queryByText("secret-token")).not.toBeInTheDocument();
	});

	it("renders unsupported schema state", async () => {
		const client = buildClient({
			getStatus: vi.fn(async () => ({
				kind: "unsupported_schema" as const,
				schemaVersion: 2,
				supportedVersions: [1],
				bridgeVersion: "2.0.0",
			})),
		});
		render(<WorkerAgentDesktopApp client={client} />);
		expect(
			await screen.findByText("Unsupported bridge schema"),
		).toBeInTheDocument();
	});
});

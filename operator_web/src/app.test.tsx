import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { OperatorWebApp } from "./app";

function renderApp(initialPath = "/dashboard") {
	return render(
		<MemoryRouter initialEntries={[initialPath]}>
			<OperatorWebApp />
		</MemoryRouter>,
	);
}

describe("Operator Web V1", () => {
	beforeEach(() => {
		sessionStorage.clear();
		vi.restoreAllMocks();
	});

	it("handles authentication token in session scope", async () => {
		vi.stubGlobal(
			"fetch",
			vi
				.fn()
				.mockResolvedValue(
					new Response(JSON.stringify({ items: [], next_cursor: null })),
				),
		);

		renderApp("/login");

		const input = screen.getByTestId("admin-token-input");
		await userEvent.type(input, "secret-token");
		await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

		expect(sessionStorage.getItem("personal-ai-operator-admin-token")).toBe(
			"secret-token",
		);
	});

	it("renders operator summary data", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi
				.fn()
				.mockResolvedValueOnce(
					new Response(JSON.stringify({ status: "ok", checks: { api: "ok" } })),
				)
				.mockResolvedValueOnce(
					new Response(
						JSON.stringify({
							status: "ok",
							checks: { api: "ok", database: "ok", artifact_storage: "ok" },
						}),
					),
				)
				.mockResolvedValueOnce(
					new Response(
						JSON.stringify({
							workers: {
								pending_approval: 0,
								online: 1,
								busy: 0,
								degraded: 0,
								offline: 0,
								draining: 0,
								disabled: 0,
								revoked: 0,
							},
							jobs: {
								created: 0,
								queued: 2,
								running: 1,
								completed_last_24h: 5,
								failed_last_24h: 1,
							},
							artifacts: { count: 3, total_size_bytes: 4096 },
							recent_failures: [],
							generated_at: "2026-07-16T12:00:00Z",
						}),
					),
				),
		);

		renderApp("/dashboard");

		expect(
			await screen.findByRole("heading", { name: "Dashboard" }),
		).toBeInTheDocument();
		expect(await screen.findByText("4.0 KiB")).toBeInTheDocument();
		expect(await screen.findByText("queued")).toBeInTheDocument();
	});

	it("renders worker state badges", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi.fn().mockResolvedValue(
				new Response(
					JSON.stringify({
						items: [
							{
								worker_id: "worker-1",
								display_name: "M5 Primary",
								state: "busy",
								trust_level: "standard",
								reported_capabilities: ["docker"],
								approved_capabilities: ["docker"],
								effective_capabilities: ["docker"],
								allowed_job_types: ["echo"],
								max_concurrent_jobs: 1,
								active_attempt_count: 1,
								available_execution_slots: 0,
								last_heartbeat_at: "2026-07-16T12:00:00Z",
								created_at: "2026-07-16T11:00:00Z",
								approved_at: "2026-07-16T11:05:00Z",
								agent_version: "1.0.0",
							},
						],
						next_cursor: null,
					}),
				),
			),
		);

		renderApp("/workers");

		expect(await screen.findByText("busy")).toBeInTheDocument();
		expect(screen.getByText("M5 Primary")).toBeInTheDocument();
	});

	it("confirms destructive worker actions", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						worker_id: "worker-1",
						display_name: "M5 Primary",
						state: "online",
						trust_level: "standard",
						reported_capabilities: ["docker"],
						approved_capabilities: ["docker"],
						effective_capabilities: ["docker"],
						allowed_job_types: ["echo"],
						max_concurrent_jobs: 1,
						active_attempt_count: 0,
						available_execution_slots: 1,
						last_heartbeat_at: "2026-07-16T12:00:00Z",
						created_at: "2026-07-16T11:00:00Z",
						approved_at: "2026-07-16T11:05:00Z",
						agent_version: "1.0.0",
					}),
				),
			)
			.mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						worker_id: "worker-1",
						display_name: "M5 Primary",
						state: "disabled",
						trust_level: "standard",
						reported_capabilities: ["docker"],
						approved_capabilities: ["docker"],
						effective_capabilities: ["docker"],
						allowed_job_types: ["echo"],
						max_concurrent_jobs: 1,
						active_attempt_count: 0,
						available_execution_slots: 1,
						last_heartbeat_at: "2026-07-16T12:00:00Z",
						created_at: "2026-07-16T11:00:00Z",
						approved_at: "2026-07-16T11:05:00Z",
						agent_version: "1.0.0",
					}),
				),
			);
		vi.stubGlobal("fetch", fetchMock);
		const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);

		renderApp("/workers/worker-1");

		await userEvent.click(await screen.findByTestId("disable-worker-button"));

		expect(confirmSpy).toHaveBeenCalled();
		expect(fetchMock).toHaveBeenCalledWith(
			"/api/v1/operator/workers/worker-1/disable",
			expect.objectContaining({ method: "POST", headers: expect.any(Headers) }),
		);
	});

	it("approves a claimed pairing flow", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						items: [
							{
								pairing_id: "pair-1",
								worker_id: "worker-1",
								state: "pending",
								display_name_requested: "M1 Secondary",
								display_name_effective: null,
								reported_capabilities: ["docker", "python_script_v1"],
								approved_capabilities: [],
								allowed_job_types: [],
								trust_level: null,
								max_concurrent_jobs: 1,
								agent_version: "1.0.0",
								created_at: "2026-07-16T12:00:00Z",
								pairing_code_expires_at: "2026-07-16T12:15:00Z",
								claimed_at: "2026-07-16T12:01:00Z",
								approved_at: null,
								rejected_at: null,
								credential_delivered_at: null,
							},
						],
						next_cursor: null,
					}),
				),
			)
			.mockResolvedValueOnce(
				new Response(JSON.stringify({ status: "approved" })),
			);
		vi.stubGlobal("fetch", fetchMock);

		renderApp("/pairings");

		expect(
			await screen.findByRole("button", { name: "M1 Secondary" }),
		).toBeInTheDocument();
		await userEvent.click(screen.getByRole("button", { name: "Approve" }));

		await waitFor(() =>
			expect(fetchMock).toHaveBeenCalledWith(
				"/api/v1/worker-pairings/pair-1/approve",
				expect.objectContaining({ method: "POST" }),
			),
		);
	});

	it("creates an echo job", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(
				new Response(JSON.stringify({ items: [], next_cursor: null })),
			)
			.mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						job_id: "job-1",
						state: "queued",
						job_type: "echo",
					}),
				),
			);
		vi.stubGlobal("fetch", fetchMock);

		renderApp("/jobs");

		await userEvent.type(
			await screen.findByRole("textbox", { name: /message/i }),
			"hello",
		);
		await userEvent.click(
			screen.getByRole("button", { name: "Create echo job" }),
		);

		await waitFor(() =>
			expect(fetchMock).toHaveBeenCalledWith(
				"/api/v1/jobs",
				expect.objectContaining({ method: "POST" }),
			),
		);
	});

	it("uploads and enqueues a python script job", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(
				new Response(JSON.stringify({ items: [], next_cursor: null })),
			)
			.mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						job_id: "draft-1",
						state: "created",
						job_type: "python_script",
					}),
				),
			)
			.mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						artifact_id: "artifact-1",
						job_id: "draft-1",
						attempt_id: null,
						role: "input",
						logical_path: "main.py",
						content_type: "text/x-python",
						size_bytes: 12,
						sha256: "x",
						created_at: "2026-07-16T12:00:00Z",
					}),
				),
			)
			.mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						job_id: "draft-1",
						job_type: "python_script",
						state: "queued",
						priority: 0,
						payload_summary: {},
						result: null,
						execution_profile: "python-safe-offline-v1",
						required_capabilities: ["docker", "python_script_v1"],
						required_trust_level: "standard",
						max_attempts: 2,
						available_at: "2026-07-16T12:00:00Z",
						created_at: "2026-07-16T12:00:00Z",
						started_at: null,
						completed_at: null,
						artifacts: [],
						attempts: [],
						audit_event_ids: [],
					}),
				),
			);
		vi.stubGlobal("fetch", fetchMock);

		renderApp("/jobs");

		const file = new File(["print('hi')"], "main.py", {
			type: "text/x-python",
		});
		fireEvent.change(await screen.findByLabelText("Python file"), {
			target: { files: [file] },
		});
		await userEvent.type(screen.getByLabelText("Arguments"), "--alpha\nbeta");
		await userEvent.click(
			screen.getByRole("button", { name: "Upload and enqueue" }),
		);

		await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4));
	});

	it("renders failed job errors", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi.fn().mockResolvedValue(
				new Response(
					JSON.stringify({
						job_id: "job-1",
						job_type: "python_script",
						state: "failed",
						priority: 0,
						payload_summary: { arguments_count: 0 },
						result: null,
						execution_profile: "python-safe-offline-v1",
						required_capabilities: ["docker"],
						required_trust_level: "standard",
						max_attempts: 1,
						available_at: "2026-07-16T12:00:00Z",
						created_at: "2026-07-16T12:00:00Z",
						started_at: "2026-07-16T12:01:00Z",
						completed_at: "2026-07-16T12:02:00Z",
						artifacts: [],
						attempts: [
							{
								attempt_id: "attempt-1",
								attempt_number: 1,
								worker_id: "worker-1",
								worker_display_name: "M5 Primary",
								state: "failed",
								lease_expires_at: null,
								started_at: "2026-07-16T12:01:00Z",
								finished_at: "2026-07-16T12:02:00Z",
								termination_reason: "failed",
								error_code: "PYTHON_SCRIPT_NON_ZERO_EXIT",
								error_message: "script failed",
							},
						],
						audit_event_ids: [],
					}),
				),
			),
		);

		renderApp("/jobs/job-1");

		expect(
			await screen.findByText(/PYTHON_SCRIPT_NON_ZERO_EXIT/),
		).toBeInTheDocument();
		expect(screen.getByText(/script failed/)).toBeInTheDocument();
	});

	it("downloads an artifact without keeping its body in app state", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		const jobDetail = {
			job_id: "job-1",
			job_type: "python_script",
			state: "completed",
			priority: 0,
			payload_summary: {},
			result: null,
			execution_profile: "python-safe-offline-v1",
			required_capabilities: [],
			required_trust_level: "standard",
			max_attempts: 1,
			available_at: "2026-07-16T12:00:00Z",
			created_at: "2026-07-16T12:00:00Z",
			started_at: null,
			completed_at: null,
			artifacts: [
				{
					artifact_id: "artifact-1",
					job_id: "job-1",
					attempt_id: null,
					role: "output" as const,
					logical_path: "result.txt",
					content_type: "text/plain",
					size_bytes: 5,
					sha256: "abc",
					created_at: "2026-07-16T12:00:00Z",
				},
			],
			attempts: [],
			audit_event_ids: [],
		};
		const fetchMock = vi.fn(
			async (input: RequestInfo | URL): Promise<Response> => {
				const url = String(input);
				if (url.endsWith("/api/v1/operator/artifacts/artifact-1/download")) {
					return new Response(new Blob(["hello"]));
				}
				return new Response(JSON.stringify(jobDetail));
			},
		);
		vi.stubGlobal("fetch", fetchMock);
		const createUrlSpy = vi
			.spyOn(URL, "createObjectURL")
			.mockReturnValue("blob:test");
		vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
		const revokeSpy = vi
			.spyOn(URL, "revokeObjectURL")
			.mockImplementation(() => {});

		renderApp("/jobs/job-1");

		await userEvent.click(
			await screen.findByRole("button", { name: "Download" }),
		);

		await waitFor(() => expect(createUrlSpy).toHaveBeenCalled());
		expect(revokeSpy).toHaveBeenCalled();
	});

	it("keeps the current page and surfaces network failures", async () => {
		sessionStorage.setItem("personal-ai-operator-admin-token", "secret-token");
		vi.stubGlobal(
			"fetch",
			vi.fn().mockRejectedValue(new Error("network down")),
		);

		renderApp("/workers");

		expect(await screen.findByText("network down")).toBeInTheDocument();
		expect(
			screen.getByRole("heading", {
				name: "Workers",
			}),
		).toBeInTheDocument();
	});
});

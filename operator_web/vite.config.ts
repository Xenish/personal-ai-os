import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
	base: "/operator/",
	plugins: [react()],
	server: {
		host: "127.0.0.1",
		port: 5173,
		proxy: {
			"/api": "http://127.0.0.1:8000",
			"/health": "http://127.0.0.1:8000",
		},
	},
	test: {
		environment: "jsdom",
		setupFiles: "./src/test/setup.ts",
	},
});

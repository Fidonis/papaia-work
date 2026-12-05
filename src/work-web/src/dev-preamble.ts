// React Fast Refresh while developing with Vite. The document from work-bff loads this module
// before src/main.tsx when WORK_WEB_DEV_URL is set; it is a file rather than an inline script,
// so the Content Security Policy needs no exception. Not part of the build (empty there).
import "@vitejs/plugin-react/preamble";

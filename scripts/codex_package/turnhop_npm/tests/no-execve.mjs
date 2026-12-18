// Forces the launcher onto its child-process fallback for older Node.js.
process.execve = undefined;

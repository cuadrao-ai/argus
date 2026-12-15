import { config } from "zod/v4/core";

// Configure validation before any object schema probes for dynamic code generation.
config({ jitless: true });

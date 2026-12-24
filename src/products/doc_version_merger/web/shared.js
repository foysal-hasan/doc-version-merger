import { api as call } from "/static/common.js";

export const api = (path, ...rest) => call("/doc-version-merger/merges" + path, ...rest);
export const when = (value) => new Date(value).toLocaleString();

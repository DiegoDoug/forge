"use client";

import dynamic from "next/dynamic";
import type { ComponentType } from "react";

import { Skeleton } from "@/components/ui/skeleton";

/**
 * Each tool's component, loaded only when its page opens. Keyed by registry
 * ID; tool-components.test.mjs checks the keys match tool-ids.json.
 */
const loading = () => <Skeleton className="h-40 w-full" />;

export const TOOL_COMPONENTS: Record<string, ComponentType> = {
  json: dynamic(() => import("@/features/converters/json-tool").then((m) => m.JsonTool), { loading }),
  yaml: dynamic(() => import("@/features/converters/yaml-tool").then((m) => m.YamlTool), { loading }),
  xml: dynamic(() => import("@/features/converters/xml-tool").then((m) => m.XmlTool), { loading }),
  csv: dynamic(() => import("@/features/converters/csv-tool").then((m) => m.CsvTool), { loading }),
  diff: dynamic(() => import("@/features/converters/diff-tool").then((m) => m.DiffTool), { loading }),
  regex: dynamic(() => import("@/features/converters/regex-tool").then((m) => m.RegexTool), { loading }),
  cron: dynamic(() => import("@/features/converters/cron-tool").then((m) => m.CronTool), { loading }),
  timestamp: dynamic(() => import("@/features/converters/timestamp-tool").then((m) => m.TimestampTool), { loading }),
  timezone: dynamic(() => import("@/features/utilities/timezone-tool").then((m) => m.TimezoneTool), { loading }),
  color: dynamic(() => import("@/features/utilities/color-tool").then((m) => m.ColorTool), { loading }),
  base64: dynamic(() => import("@/features/crypto/base64-hash-tool").then((m) => m.Base64Tool), { loading }),
  url_encode: dynamic(() => import("@/features/converters/url-unicode-tool").then((m) => m.UrlEncodeTool), { loading }),
  unicode: dynamic(() => import("@/features/converters/url-unicode-tool").then((m) => m.UnicodeInspector), { loading }),
  qr: dynamic(() => import("@/features/utilities/qr-tool").then((m) => m.QrTool), { loading }),
  hash: dynamic(() => import("@/features/crypto/base64-hash-tool").then((m) => m.HashTool), { loading }),
  checksum: dynamic(() => import("@/features/utilities/checksum-tool").then((m) => m.ChecksumTool), { loading }),
  jwt: dynamic(() => import("@/features/crypto/jwt-tool").then((m) => m.JwtDecodeTool), { loading }),
  jwt_verify: dynamic(() => import("@/features/crypto/jwt-tool").then((m) => m.JwtVerifyTool), { loading }),
  jwt_build: dynamic(() => import("@/features/crypto/jwt-tool").then((m) => m.JwtBuildTool), { loading }),
  aes: dynamic(() => import("@/features/crypto/aes-tool").then((m) => m.AesTool), { loading }),
  rsa: dynamic(() => import("@/features/crypto/asymmetric-tool").then((m) => m.RsaTool), { loading }),
  ecc: dynamic(() => import("@/features/crypto/asymmetric-tool").then((m) => m.EccTool), { loading }),
  entropy: dynamic(() => import("@/features/generators/entropy-estimator").then((m) => m.EntropyEstimator), { loading }),
  password: dynamic(() => import("@/features/generators/password-generator").then((m) => m.PasswordGenerator), { loading }),
  uuid: dynamic(() => import("@/features/generators/simple-generators").then((m) => m.UuidGenerator), { loading }),
  nanoid: dynamic(() => import("@/features/generators/simple-generators").then((m) => m.NanoIdGenerator), { loading }),
  random_bytes: dynamic(() => import("@/features/generators/simple-generators").then((m) => m.RandomBytesGenerator), { loading }),
  api_key: dynamic(() => import("@/features/generators/simple-generators").then((m) => m.ApiKeyGenerator), { loading }),
  jwt_secret: dynamic(() => import("@/features/generators/simple-generators").then((m) => m.JwtSecretGenerator), { loading }),
  file_convert: dynamic(() => import("@/features/tools/file-convert-tool").then((m) => m.FileConvertTool), { loading }),
};

#!/usr/bin/env node
/**
 * npm CLI wrapper for music-game-skill.
 *
 * Commands:
 *   npx music-game-skill generate --file song.mp3 [--theme cyberpunk] [--out game.html]
 *   npx music-game-skill install [--target ~/.agents/skills]
 *   npx music-game-skill check
 */

import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PKG_ROOT = path.resolve(__dirname, "..");
const SKILL_SRC = path.join(PKG_ROOT, "skills", "music-game");
const GENERATOR_SCRIPT = path.join(SKILL_SRC, "scripts", "generate_game.py");

function hasCommand(cmd) {
  const probe = spawnSync(process.platform === "win32" ? "where" : "which", [cmd], {
    stdio: "ignore",
  });
  return probe.status === 0;
}

function runCheck() {
  const tools = ["uv", "python3", "ffmpeg", "yt-dlp"];
  console.log("music-game-skill environment check:\n");
  for (const tool of tools) {
    const ok = hasCommand(tool);
    const note =
      tool === "uv"
        ? "(recommended — auto-installs librosa)"
        : tool === "yt-dlp"
          ? "(optional — enables --song YouTube search)"
          : tool === "ffmpeg"
            ? "(recommended — MP3 decode & compression)"
            : "(fallback runtime)";
    console.log(`  ${ok ? "[OK]     " : "[MISSING]"} ${tool.padEnd(8)} ${note}`);
  }
  console.log(`\nSkill directory: ${SKILL_SRC}`);
}

function runInstall(args) {
  let targetBase = path.join(os.homedir(), ".agents", "skills");
  for (let i = 0; i < args.length; i++) {
    if (args[i] === "--target" && args[i + 1]) {
      targetBase = path.resolve(args[i + 1]);
      i++;
    } else if (args[i] === "--claude") {
      targetBase = path.join(os.homedir(), ".claude", "skills");
    }
  }

  const dest = path.join(targetBase, "music-game");
  fs.mkdirSync(targetBase, { recursive: true });
  fs.cpSync(SKILL_SRC, dest, { recursive: true, force: true });
  console.log(`Installed music-game skill to: ${dest}`);
}

function runGenerate(args) {
  const useUv = hasCommand("uv") && !args.includes("--no-uv");
  const forwardArgs = args.filter((a) => a !== "--no-uv");
  const cmd = useUv ? "uv" : "python3";
  const cmdArgs = useUv ? ["run", GENERATOR_SCRIPT, ...forwardArgs] : [GENERATOR_SCRIPT, ...forwardArgs];

  if (!hasCommand(cmd)) {
    console.error(`Error: neither 'uv' nor 'python3' was found on PATH.`);
    process.exit(1);
  }

  const res = spawnSync(cmd, cmdArgs, { stdio: "inherit" });
  process.exit(res.status ?? 1);
}

function printHelp() {
  console.log(`music-game-skill — Turn any song into a playable single-file HTML rhythm game

Usage:
  music-game-skill generate --file <audio> [options]
  music-game-skill generate --song "<query>" [options]
  music-game-skill install [--target <dir> | --claude]
  music-game-skill check

Cross-agent install via skills CLI:
  npx skills add jasonli0226/music-game-skill
`);
}

const [, , subcommand, ...rest] = process.argv;

switch (subcommand) {
  case "generate":
  case "gen":
    runGenerate(rest);
    break;
  case "install":
    runInstall(rest);
    break;
  case "check":
    runCheck();
    break;
  case "-h":
  case "--help":
  case undefined:
    printHelp();
    break;
  default:
    // Allow shorthand: `npx music-game-skill --file song.mp3`
    if (subcommand.startsWith("-")) {
      runGenerate([subcommand, ...rest]);
    } else {
      console.error(`Unknown command: ${subcommand}\n`);
      printHelp();
      process.exit(1);
    }
}

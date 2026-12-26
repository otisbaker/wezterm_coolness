local wezterm = require("wezterm")
local act = wezterm.action
local config = wezterm.config_builder()

-- ============================================================================
-- Catppuccin Frappe Palette
-- ============================================================================
local P = {
  crust    = "#232634",
  mantle   = "#292c3c",
  base     = "#303446",
  surface0 = "#414559",
  surface1 = "#51576d",
  surface2 = "#626880",
  overlay0 = "#737994",
  subtext0 = "#a5adce",
  text     = "#c6d0f5",
  lavender = "#babbf1",
  blue     = "#8caaee",
  sapphire = "#85c1dc",
  teal     = "#81c8be",
  green    = "#a6d189",
  yellow   = "#e5c890",
  peach    = "#ef9f76",
  red      = "#e78284",
  mauve    = "#ca9ee6",
  pink     = "#f4b8e4",
}

local HOME = wezterm.home_dir
local MONITOR_SCRIPT = HOME .. "/.config/wezterm/scripts/ai-monitor.py"
local PROBE_SCRIPT = HOME .. "/.config/wezterm/scripts/status-probe.py"
local SUMMARY_PATH = HOME .. "/.cache/agy-sessions/_summary.json"
local PROBE_STATE_PATH = HOME .. "/.cache/wezterm-status/state.json"
local DEV_DIR = HOME .. "/dev"

local last_probe_ts = 0
local last_probe_cwd = ""

-- Set to false to disable Python probe scripts (performance)
local ENABLE_PROBE = true
local live_ai = {
  total = 0,
  working = 0,
  waiting = 0,
  approval = 0,
  answer = 0,
  idle = 0,
  error = 0,
  by_pane = {},
  by_tab = {},
  waiting_project = nil,
  waiting_reason = nil,
  waiting_tool = nil,
  active_project = nil,
  active_status = nil,
  active_tool = nil,
  error_project = nil,
  error_tool = nil,
  idle_project = nil,
  idle_status = nil,
  idle_tool = nil,
  single_tool = nil,
}

-- ============================================================================
-- Visuals, Typography & Frosted Transparency
-- ============================================================================
config.color_scheme = "Catppuccin Frappe"
config.front_end = "WebGpu"
config.max_fps = 120
config.animation_fps = 60

config.font = wezterm.font_with_fallback({
  {
    family = "JetBrainsMono Nerd Font",
    weight = "Regular",
    harfbuzz_features = { "calt=1", "clig=1", "liga=1" },
  },
  "Apple Color Emoji",
})
config.font_size = 13.5
config.line_height = 1.15
config.freetype_load_target = "Light"

config.window_decorations = "TITLE | RESIZE"
config.window_background_opacity = 0.88
config.macos_window_background_blur = 28
config.window_padding = { left = 12, right = 12, top = 10, bottom = 8 }
config.initial_cols = 150
config.initial_rows = 42

config.inactive_pane_hsb = {
  saturation = 0.88,
  brightness = 0.78,
}

config.default_cursor_style = "BlinkingBar"
config.cursor_blink_rate = 550
config.scrollback_lines = 20000
config.audible_bell = "Disabled"
config.visual_bell = {
  fade_in_duration_ms = 60,
  fade_out_duration_ms = 100,
  target = "CursorColor",
}

-- Make Left Option act as Alt/Meta for word jumping (Opt+B/F, Opt+Backspace)
config.send_composed_key_when_left_alt_is_pressed = false
config.send_composed_key_when_right_alt_is_pressed = true

-- Tab Bar Styling
config.status_update_interval = 500
config.use_fancy_tab_bar = false
config.tab_bar_at_bottom = true
config.tab_max_width = 44
config.hide_tab_bar_if_only_one_tab = false
config.show_new_tab_button_in_tab_bar = true
config.tab_bar_style = {
  new_tab = wezterm.format({
    { Background = { Color = P.mantle } },
    { Foreground = { Color = P.surface0 } },
    { Text = " " },
    { Background = { Color = P.surface0 } },
    { Foreground = { Color = P.subtext0 } },
    { Attribute = { Intensity = "Bold" } },
    { Text = " + " },
    { Background = { Color = P.mantle } },
    { Foreground = { Color = P.surface0 } },
    { Text = "" },
  }),
  new_tab_hover = wezterm.format({
    { Background = { Color = P.mantle } },
    { Foreground = { Color = P.blue } },
    { Text = " " },
    { Background = { Color = P.blue } },
    { Foreground = { Color = P.crust } },
    { Attribute = { Intensity = "Bold" } },
    { Text = " + " },
    { Background = { Color = P.mantle } },
    { Foreground = { Color = P.blue } },
    { Text = "" },
  }),
}

config.colors = {
  split = P.surface1,
  tab_bar = {
    background = P.mantle,
    active_tab = {
      bg_color = P.mauve,
      fg_color = P.crust,
      intensity = "Bold",
    },
    inactive_tab = {
      bg_color = P.surface0,
      fg_color = P.subtext0,
    },
    inactive_tab_hover = {
      bg_color = P.surface1,
      fg_color = P.text,
    },
    new_tab = {
      bg_color = P.mantle,
      fg_color = P.overlay0,
    },
    new_tab_hover = {
      bg_color = P.surface0,
      fg_color = P.text,
    },
  },
}

-- ============================================================================
-- Helpers
-- ============================================================================
local function basename(path)
  if not path or path == "" then
    return ""
  end
  path = path:gsub("/+$", "")
  return path:match("([^/]+)$") or path
end

local function extract_cwd(pane)
  local cwd_uri = pane:get_current_working_dir()
  if not cwd_uri then
    return HOME
  end
  local path = nil
  if type(cwd_uri) == "userdata" then
    path = cwd_uri.file_path
  elseif type(cwd_uri) == "string" then
    path = cwd_uri:gsub("^file://[^/]*", "")
  end
  if not path or path == "" then
    return HOME
  end
  -- URL-decode %20 etc.
  path = path:gsub("%%(%x%x)", function(hex)
    return string.char(tonumber(hex, 16))
  end)
  return path
end

local function format_cwd(path, max_len)
  if not path or path == "" then
    return ""
  end
  max_len = max_len or 32

  local clean = path:gsub("/+$", "")
  if clean == "" then
    clean = "/"
  end

  local home = HOME:gsub("/+$", "")
  local display = clean
  if clean == home then
    display = "~"
  elseif home ~= "" and clean:sub(1, #home + 1) == home .. "/" then
    display = "~" .. clean:sub(#home + 1)
  end

  local width = wezterm.column_width and wezterm.column_width(display) or #display
  if width <= max_len then
    return display
  end

  local is_home = display:sub(1, 2) == "~/"
  local is_root = display:sub(1, 1) == "/"
  local body = is_home and display:sub(3) or (is_root and display:sub(2) or display)
  local prefix = is_home and "~/" or (is_root and "/" or "")

  local parts = {}
  for part in body:gmatch("[^/]+") do
    table.insert(parts, part)
  end

  if #parts >= 3 then
    local two_tail = prefix .. "…/" .. parts[#parts - 1] .. "/" .. parts[#parts]
    local w2 = wezterm.column_width and wezterm.column_width(two_tail) or #two_tail
    if w2 <= max_len then
      return two_tail
    end
  end

  if #parts >= 2 then
    local one_tail = prefix .. "…/" .. parts[#parts]
    local w1 = wezterm.column_width and wezterm.column_width(one_tail) or #one_tail
    if w1 <= max_len then
      return one_tail
    end
    return wezterm.truncate_right(one_tail, math.max(1, max_len - 1)) .. "…"
  end

  return wezterm.truncate_right(display, math.max(1, max_len - 1)) .. "…"
end

local function is_git_repo(dir)
  local ok, stdout = wezterm.run_child_process({
    "/usr/bin/git",
    "-C",
    dir,
    "rev-parse",
    "--is-inside-work-tree",
  })
  return ok and stdout and stdout:match("true") ~= nil
end

local function process_icon(proc_name)
  local name = basename(proc_name or ""):lower()
  if name == "antigravity" or name == "agy" then
    return "󰚩", P.mauve
  elseif name == "lazygit" then
    return "󰊢", P.peach
  elseif name == "nvim" or name == "vim" then
    return "", P.green
  elseif name == "python" or name == "python3" then
    return "", P.yellow
  elseif name == "node" or name == "bun" or name == "deno" then
    return "", P.green
  elseif name == "go" then
    return "", P.sapphire
  elseif name == "cargo" or name == "rustc" then
    return "󱘗", P.peach
  elseif name == "docker" then
    return "", P.blue
  elseif name == "ssh" then
    return "", P.red
  elseif name == "opencode" or name == "oc" or name == ".opencode" then
    return "🤖", P.blue
  elseif name == "claude" then
    return "🧠", P.pink
  elseif name == "gemini" then
    return "✦", P.sapphire
  else
    return "", P.blue
  end
end

local function read_json_file(path)
  local f = io.open(path, "r")
  if not f then
    return nil
  end
  local raw = f:read("*a")
  f:close()
  if not raw or raw == "" then
    return nil
  end
  local ok, data = pcall(wezterm.json_parse, raw)
  if not ok or type(data) ~= "table" then
    return nil
  end
  return data
end

local function read_agy_summary()
  local data = read_json_file(SUMMARY_PATH)
  if not data then
    return nil
  end
  -- Ignore very stale summaries (> 10 minutes old)
  if data.updated_at and (os.time() - data.updated_at) > 600 then
    return nil
  end
  return data
end

local function maybe_refresh_probe(cwd)
  local now = os.time()
  if cwd ~= last_probe_cwd or (now - last_probe_ts) >= 4 then
    last_probe_ts = now
    last_probe_cwd = cwd
    wezterm.background_child_process({
      "/usr/bin/env",
      "PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
      "python3",
      PROBE_SCRIPT,
      cwd,
    })
  end
end

local function runtime_color(name)
  if name == "python" then
    return P.yellow
  elseif name == "java" then
    return P.red
  elseif name == "node" then
    return P.green
  elseif name == "go" then
    return P.sapphire
  elseif name == "rust" then
    return P.peach
  end
  return P.lavender
end

local AI_PRIO = {
  error = 0,
  waiting = 1,
  thinking = 2,
  working = 3,
  idle = 4,
  ready = 5,
}

local AI_TOOL_META = {
  antigravity = { icon = "󰚩", color = P.mauve, label = "agy" },
  claude      = { icon = "🧠", color = P.pink, label = "claude" },
  opencode    = { icon = "🤖", color = P.blue, label = "opencode" },
  gemini      = { icon = "✦", color = P.sapphire, label = "gemini" },
}

local function ai_tool_icon(tool)
  local meta = tool and AI_TOOL_META[tool]
  return meta and meta.icon or "󰚩"
end

local function has_braille_spinner(s)
  if not s or s == "" then
    return false
  end
  -- UTF-8 Braille Patterns U+2801..U+28FF: E2 A0 81 .. E2 A3 BF
  local i = 1
  local len = #s
  while i <= len - 2 do
    local b1, b2, b3 = s:byte(i, i + 2)
    if b1 == 0xE2 and b2 >= 0xA0 and b2 <= 0xA3 and b3 >= 0x80 and b3 <= 0xBF then
      if not (b2 == 0xA0 and b3 == 0x80) then
        return true
      end
    end
    i = i + 1
  end
  return false
end

-- Identify which AI CLI (if any) is actually running in a pane based on live process
-- name and title. Never trusts stale summary.by_pane entries (pane IDs are recycled
-- across WezTerm restarts) and never matches shells or unrelated tools by directory title.
local function detect_pane_ai_tool(proc_name, pane_title)
  local proc = basename(proc_name or ""):lower()
  local ptitle = (pane_title or ""):lower()

  if proc == "antigravity" or proc == "agy" or proc == "antigravity-cli" then
    return "antigravity"
  elseif proc == "claude" then
    return "claude"
  elseif proc == "opencode" or proc == "oc" or proc == ".opencode" then
    return "opencode"
  elseif proc == "gemini" then
    return "gemini"
  end

  if ptitle == "antigravity" then
    return "antigravity"
  end

  -- Only check title heuristics for JS runtimes, semver native binaries (Claude), or unknown proc
  local is_semver = proc:match("^%d+%.%d+") ~= nil
  local is_runtime = (proc == "" or proc == "node" or proc == "bun" or proc == "deno" or is_semver)
  if not is_runtime then
    return nil
  end

  if
    ptitle == "claude"
    or ptitle:find("claude code", 1, true)
    or ptitle:find("✳", 1, true)
    or (is_semver and (ptitle:find("claude", 1, true) or has_braille_spinner(pane_title)))
    or (proc == "node" and has_braille_spinner(pane_title))
  then
    return "claude"
  elseif ptitle == "opencode" or ptitle:match("^oc%s*|") or (proc == "" and ptitle:find("opencode", 1, true)) then
    return "opencode"
  elseif
    ptitle == "gemini"
    or ptitle:match("^gemini%s")
    or ptitle:find("◇", 1, true)
    or ptitle:find("✦", 1, true)
    or ptitle:find("✋", 1, true)
  then
    return "gemini"
  end

  return nil
end

local function normalize_cwd_uri(cwd_uri)
  if not cwd_uri then
    return ""
  end
  local p = type(cwd_uri) == "userdata" and cwd_uri.file_path or tostring(cwd_uri):gsub("^file://[^/]*", "")
  if not p then
    return ""
  end
  p = p:gsub("%%(%x%x)", function(hex)
    return string.char(tonumber(hex, 16))
  end)
  return (p:gsub("/+$", ""))
end

local APPROVAL_MARKERS = {
  "do you want to proceed?",
  "do you want to create",
  "do you want to make this edit",
  "do you want to run",
  "yes, accept this change",
  "yes, and always allow",
  "yes, and don't ask again",
  "no, and always deny",
  "no, and tell ",
  "allow once",
  "allow always",
  "allow for this session",
  "permission required",
  "waiting for user confirmation",
  "action required",
  "no, suggest changes",
  "nothing has been written to your file yet.",
  "yes, allow",
  "always allow",
  "run outside sandbox",
}

local QUESTION_UI_MARKERS = {
  "answer question",
  "type your own",
  "type your answer",
  "type something.",
  "chat about this",
  "custom answer",
  "enter to submit",
  "enter to select",
  "space to toggle",
  "select an option",
  "other (type",
}

local ACTIVE_MARKERS = {
  "esc to cancel",
  "esc to interrupt",
  "esc interrupt",
  "esc again to interrupt",
  "ctrl+c to interrupt",
  "ctrl+c to cancel",
}

local function contains_any(text, markers)
  for _, m in ipairs(markers) do
    if text:find(m, 1, true) then
      return true
    end
  end
  return false
end

local function is_hrule_line(s)
  return s:find("────────", 1, true) ~= nil
    or s:find("━━━━━━━━", 1, true) ~= nil
    or s:find("════════", 1, true) ~= nil
end

local function is_prompt_input_line(s)
  if s:sub(1, 1) == ">" or s:find("^❯") then
    return true
  end
  -- Boxed prompt (Gemini CLI): │ > ... or │ ❯ ...
  if s:find("^│") then
    local inner = s:gsub("^│%s*", "")
    if inner:sub(1, 1) == ">" or inner:find("^❯") then
      return true
    end
  elseif s:find("^┃") then
    local inner = s:gsub("^┃%s*", "")
    if inner:sub(1, 1) == ">" or inner:find("^❯") then
      return true
    end
  end
  return false
end

local function find_prompt_box_top_rule(lines)
  -- Normal input box at bottom:
  --   agy/claude: ──── / > or ❯ ... / ──── / footer
  --   gemini:     ╭──── / │ > ... / ╰──── / footer
  -- Returns the index of the TOP horizontal rule if the prompt box is open, else nil.
  local n = #lines
  local bottom_rule = nil
  for i = n, math.max(1, n - 4), -1 do
    local s = lines[i]:match("^%s*(.-)%s*$")
    if is_hrule_line(s) then
      bottom_rule = i
      break
    end
  end
  if not bottom_rule or bottom_rule < 3 then
    return nil
  end
  local saw_prompt = false
  for i = bottom_rule - 1, math.max(1, bottom_rule - 8), -1 do
    local s = lines[i]:match("^%s*(.-)%s*$")
    if is_hrule_line(s) then
      if saw_prompt then
        return i
      end
      return nil
    elseif is_prompt_input_line(s) then
      saw_prompt = true
    end
  end
  return nil
end

local function inspect_opencode_screen(lines, footer_low)
  local bottom_parts = {}
  for i = math.max(1, #lines - 4), #lines do
    table.insert(bottom_parts, lines[i]:lower())
  end
  local bottom_low = table.concat(bottom_parts, "\n")

  local tail_parts = {}
  for i = math.max(1, #lines - 13), #lines do
    table.insert(tail_parts, lines[i]:lower())
  end
  local tail_low = table.concat(tail_parts, "\n")

  -- Approval / permission overlay
  if
    tail_low:find("permission required", 1, true)
    or tail_low:find("do you want to proceed?", 1, true)
    or tail_low:find("run outside sandbox", 1, true)
    or (
      (tail_low:find("allow once", 1, true) or tail_low:find("allow always", 1, true))
      and (tail_low:find("reject", 1, true) or tail_low:find("deny", 1, true) or bottom_low:find("enter", 1, true) or bottom_low:find("esc", 1, true))
    )
  then
    return "waiting", "approval"
  end

  -- Question overlay
  if contains_any(tail_low, QUESTION_UI_MARKERS) then
    return "waiting", "answer"
  end

  -- Active generation / tool execution in OpenCode's bottom status strip
  if
    contains_any(bottom_low, ACTIVE_MARKERS)
    or bottom_low:find("generating...", 1, true)
    or bottom_low:find("compacting...", 1, true)
    or bottom_low:find("thinking...", 1, true)
    or bottom_low:find("working...", 1, true)
    or bottom_low:find("reasoning...", 1, true)
    or has_braille_spinner(bottom_low)
  then
    return "active", nil
  end

  -- Idle / ready
  return "not_active", nil
end

local function inspect_mux_pane_ai(mux_pane, tool, raw_title)
  local title = raw_title or ""
  local ok, text = pcall(function()
    return mux_pane:get_lines_as_text()
  end)
  if not ok or not text or text == "" then
    if tool == "gemini" then
      if title:find("✋", 1, true) then
        return "waiting", "approval"
      elseif title:find("✦", 1, true) then
        return "active", nil
      elseif title:find("◇", 1, true) then
        return "not_active", nil
      end
    elseif tool == "claude" and has_braille_spinner(title) then
      return "active", nil
    end
    return nil, nil
  end

  local lines = {}
  for ln in text:gmatch("[^\r\n]+") do
    if ln:match("%S") then
      table.insert(lines, ln)
    end
  end
  if #lines == 0 then
    return nil, nil
  end

  local footer_parts = {}
  for i = math.max(1, #lines - 2), #lines do
    table.insert(footer_parts, lines[i]:lower())
  end
  local footer_low = table.concat(footer_parts, "\n")

  if tool == "opencode" then
    return inspect_opencode_screen(lines, footer_low)
  end

  local top_rule = find_prompt_box_top_rule(lines)

  -- If normal prompt box is NOT present, an approval or question overlay may be active
  if not top_rule then
    local tail_parts = {}
    for i = math.max(1, #lines - 13), #lines do
      table.insert(tail_parts, lines[i]:lower())
    end
    local tail_low = table.concat(tail_parts, "\n")

    local bottom_parts = {}
    for i = math.max(1, #lines - 4), #lines do
      table.insert(bottom_parts, lines[i]:lower())
    end
    local bottom_low = table.concat(bottom_parts, "\n")

    if contains_any(tail_low, APPROVAL_MARKERS) then
      return "waiting", "approval"
    end
    if contains_any(tail_low, QUESTION_UI_MARKERS) then
      return "waiting", "answer"
    end

    -- Numbered choice menu (1. ... and 2. ...) without an input box -> approval or question
    if tail_low:find("1%.") and tail_low:find("2%.") then
      if
        tail_low:find("allow", 1, true)
        or tail_low:find("deny", 1, true)
        or tail_low:find("approve", 1, true)
        or tail_low:find("reject", 1, true)
        or tail_low:find("proceed", 1, true)
        or tail_low:find("sandbox", 1, true)
      then
        return "waiting", "approval"
      end
      return "waiting", "answer"
    end

    local has_modal_footer = footer_low:find("enter to", 1, true)
      or footer_low:find("to select", 1, true)
      or footer_low:find("to confirm", 1, true)
      or footer_low:find("to submit", 1, true)
      or footer_low:find("y/n", 1, true)
    if has_modal_footer then
      if
        tail_low:find("allow", 1, true)
        or tail_low:find("deny", 1, true)
        or tail_low:find("approve", 1, true)
        or tail_low:find("reject", 1, true)
        or tail_low:find("proceed", 1, true)
      then
        return "waiting", "approval"
      end
      return "waiting", "answer"
    end

    if tool == "gemini" and title:find("✋", 1, true) then
      return "waiting", "approval"
    end

    if contains_any(bottom_low, ACTIVE_MARKERS) then
      return "active", nil
    end
    if (tool == "gemini" and title:find("✦", 1, true)) or (tool == "claude" and has_braille_spinner(title)) then
      return "active", nil
    end
    if (tool == "gemini" and title:find("◇", 1, true)) or footer_low:find("? for shortcuts", 1, true) then
      return "not_active", nil
    end

    return nil, nil
  end

  -- Normal prompt box IS present: never false-trigger on old chat history above it.
  -- Check both footer (below box) and the 1-3 lines immediately above top_rule
  -- (Claude Code & Gemini CLI render their active spinner + "esc to interrupt/cancel" right above the box).
  local zone_parts = { footer_low }
  for i = math.max(1, top_rule - 3), top_rule - 1 do
    table.insert(zone_parts, lines[i]:lower())
  end
  local status_zone_low = table.concat(zone_parts, "\n")

  if contains_any(status_zone_low, ACTIVE_MARKERS) then
    return "active", nil
  end
  if tool == "gemini" then
    if title:find("✋", 1, true) then
      return "waiting", "approval"
    elseif title:find("✦", 1, true) then
      return "active", nil
    end
  elseif tool == "claude" and has_braille_spinner(title) then
    return "active", nil
  end

  -- Idle prompt box: check if the last assistant line above top_rule asks a real question
  if top_rule > 1 then
    for i = top_rule - 1, math.max(1, top_rule - 3), -1 do
      local s = lines[i]:match("^%s*(.-)%s*$")
      local skip = (s == "")
        or s:sub(1, 1) == ">"
        or s:find("^┃")
        or s:find("^│")
        or s:find("^●")
        or s:find("^○")
        or s:find("^▄")
        or s:find("^▀")
        or s:find("^❯")
        or s:find("^")
        or s:find("^╭")
        or s:find("^╰")
        or s:find("^─")
      if not skip then
        if s:match("%?[%s%)%]]*$") then
          local low_s = s:lower()
          local is_signoff = low_s:find("anything else", 1, true)
            or low_s:find("how can i help", 1, true)
            or low_s:find("how may i help", 1, true)
            or low_s:find("let me know", 1, true)
            or low_s:find("need anything", 1, true)
            or low_s:find("other questions", 1, true)
          if not is_signoff then
            return "waiting", "answer"
          end
        end
        break
      end
    end
  end

  return "not_active", nil
end

local function refresh_live_ai(summary)
  local by_pane = {}
  local by_tab = {}
  local total, working, waiting, approval, answer, idle, err = 0, 0, 0, 0, 0, 0, 0
  local waiting_project, waiting_reason, waiting_tool = nil, nil, nil
  local active_project, active_status, active_tool = nil, nil, nil
  local error_project, error_tool = nil, nil
  local idle_project, idle_status, idle_tool = nil, nil, nil
  local single_tool = nil
  local mixed_tools = false

  local sum_by_pane = (summary and summary.by_pane) or {}
  local sum_by_pane_tool = (summary and summary.by_pane_tool) or {}
  local sum_by_cwd = (summary and summary.by_cwd) or {}

  for _, mux_win in ipairs(wezterm.mux.all_windows()) do
    for _, mux_tab in ipairs(mux_win:tabs()) do
      local tid = tostring(mux_tab:tab_id())
      for _, p in ipairs(mux_tab:panes()) do
        local pid_str = tostring(p:pane_id())
        local proc_name = p:get_foreground_process_name() or ""
        local raw_title = p:get_title() or ""
        -- Only treat a pane as an AI session if its live foreground process/title matches
        -- a supported AI CLI. Never fall back to a stale summary's by_pane entry: WezTerm
        -- pane IDs are recycled across restarts.
        local tool = detect_pane_ai_tool(proc_name, raw_title)

        if tool then
          if not single_tool then
            single_tool = tool
          elseif single_tool ~= tool then
            mixed_tools = true
          end

          local cwd = normalize_cwd_uri(p:get_current_working_dir())
          local proj = basename(cwd)
          if proj == "" then
            proj = (AI_TOOL_META[tool] and AI_TOOL_META[tool].label) or tool
          end

          -- Only apply agy-hook.py summary state to confirmed Antigravity panes
          -- (or matching tool entries if by_pane_tool is present).
          local hook_st = nil
          if tool == "antigravity" then
            local sum_tool = sum_by_pane_tool[pid_str]
            if not sum_tool or sum_tool == "antigravity" then
              hook_st = sum_by_pane[pid_str]
            end
            if not hook_st then
              hook_st = sum_by_cwd[cwd] or sum_by_cwd[cwd .. "/"]
            end
          elseif sum_by_pane_tool[pid_str] == tool then
            hook_st = sum_by_pane[pid_str]
          end

          local scr_st, scr_reason = inspect_mux_pane_ai(p, tool, raw_title)

          local st = hook_st or "ready"
          local reason = nil
          if scr_st == "waiting" then
            st = "waiting"
            reason = scr_reason or "answer"
          elseif hook_st == "error" then
            st = "error"
          elseif scr_st == "active" then
            if st ~= "thinking" and st ~= "working" then
              st = "thinking"
            end
          elseif scr_st == "not_active" then
            if st == "thinking" or st == "working" or st == "waiting" then
              st = "idle"
            elseif not hook_st then
              st = "idle"
            end
          end

          by_pane[pid_str] = { status = st, tool = tool }
          local cur_tab = by_tab[tid]
          if not cur_tab or (AI_PRIO[st] or 99) < (AI_PRIO[cur_tab.status] or 99) then
            by_tab[tid] = { status = st, tool = tool }
          end

          total = total + 1
          if st == "error" then
            err = err + 1
            if not error_project then
              error_project = proj
              error_tool = tool
            end
          elseif st == "waiting" then
            waiting = waiting + 1
            local r = reason or "answer"
            if r == "approval" then
              approval = approval + 1
            else
              answer = answer + 1
            end
            if not waiting_project or (r == "approval" and waiting_reason ~= "approval") then
              waiting_project = proj
              waiting_reason = r
              waiting_tool = tool
            end
          elseif st == "thinking" or st == "working" then
            working = working + 1
            if not active_project then
              active_project = proj
              active_status = st
              active_tool = tool
            end
          else
            idle = idle + 1
            if not idle_project then
              idle_project = proj
              idle_status = st
              idle_tool = tool
            end
          end
        end
      end
    end
  end

  live_ai = {
    total = total,
    working = working,
    waiting = waiting,
    approval = approval,
    answer = answer,
    idle = idle,
    error = err,
    by_pane = by_pane,
    by_tab = by_tab,
    waiting_project = waiting_project,
    waiting_reason = waiting_reason,
    waiting_tool = waiting_tool,
    active_project = active_project,
    active_status = active_status,
    active_tool = active_tool,
    error_project = error_project,
    error_tool = error_tool,
    idle_project = idle_project,
    idle_status = idle_status,
    idle_tool = idle_tool,
    single_tool = (not mixed_tools) and single_tool or nil,
  }
end

local function tab_ai_status(tab, summary)
  -- Prefer real-time in-memory WezTerm pane inspection (all AI tools, instant approvals/questions)
  local tid = tostring(tab.tab_id)
  if live_ai.by_tab and live_ai.by_tab[tid] then
    return live_ai.by_tab[tid].status, live_ai.by_tab[tid].tool
  end

  local by_pane = (summary and summary.by_pane) or {}
  local by_pane_tool = (summary and summary.by_pane_tool) or {}
  local by_cwd = (summary and summary.by_cwd) or {}
  local best_st = nil
  local best_tool = nil
  local best_prio = 99

  for _, p in ipairs(tab.panes) do
    local pid_str = tostring(p.pane_id)
    -- Always verify the live pane is actually an AI tool before reading any cached status
    local tool = detect_pane_ai_tool(p.foreground_process_name, p.title)
    if tool then
      local live_entry = live_ai.by_pane and live_ai.by_pane[pid_str]
      local st = live_entry and live_entry.status or nil
      if not st and tool == "antigravity" then
        local sum_tool = by_pane_tool[pid_str]
        if not sum_tool or sum_tool == "antigravity" then
          st = by_pane[pid_str]
        end
        if not st then
          local c = normalize_cwd_uri(p.current_working_dir)
          st = by_cwd[c] or by_cwd[c .. "/"]
        end
      elseif not st and by_pane_tool[pid_str] == tool then
        st = by_pane[pid_str]
      end
      st = st or "ready"

      if (AI_PRIO[st] or 99) < best_prio then
        best_st = st
        best_tool = tool
        best_prio = AI_PRIO[st] or 99
      end
    end
  end
  return best_st, best_tool
end

-- ============================================================================
-- Custom Pill Tab Bar (Color-coded by Antigravity Session Status)
-- ============================================================================
wezterm.on("format-tab-title", function(tab, _tabs, _panes, _cfg, hover, max_width)
  local pane = tab.active_pane
  local icon, icon_color = process_icon(pane.foreground_process_name)

  local title = tab.tab_title
  if not title or #title == 0 then
    local p = normalize_cwd_uri(pane.current_working_dir)
    local dir_name = basename(p)
    if p == HOME then
      dir_name = "~"
    end
    if dir_name ~= "" then
      title = dir_name
    else
      title = pane.title
    end
  end

  local zoomed = ""
  for _, p in ipairs(tab.panes) do
    if p.is_zoomed then
      zoomed = " 󰁌"
      break
    end
  end

  local summary = read_agy_summary()
  local ai_status, ai_tool = tab_ai_status(tab, summary)

  local idx = tab.tab_index + 1
  local raw_label = string.format("%d %s%s", idx, title, zoomed)
  -- Don't let a small pre-format max_width chop short tab names like "dev"
  local avail = math.min(28, math.max(18, max_width - 5))
  local label = raw_label
  local col_w = wezterm.column_width and wezterm.column_width(raw_label) or #raw_label
  if col_w > avail then
    label = wezterm.truncate_right(raw_label, math.max(1, avail - 1)) .. "…"
  end

  local bg = P.surface0
  local fg = P.subtext0
  local ic = icon_color
  local bold = tab.is_active

  if ai_status == "error" then
    icon = "✗"
    bg = P.red
    fg = P.crust
    ic = P.crust
    bold = true
  elseif ai_status == "waiting" then
    icon = "󰂞"
    bg = P.yellow
    fg = P.crust
    ic = P.crust
    bold = true
  elseif ai_status == "thinking" or ai_status == "working" then
    icon = ai_tool_icon(ai_tool)
    if tab.is_active then
      bg = P.peach
      fg = P.crust
      ic = P.crust
    else
      bg = hover and "#75544a" or "#664940"
      fg = P.peach
      ic = P.peach
    end
  elseif ai_status == "idle" or ai_status == "ready" then
    icon = ai_tool_icon(ai_tool)
    if tab.is_active then
      bg = P.green
      fg = P.crust
      ic = P.crust
    else
      bg = hover and "#4c6e5c" or "#405d4e"
      fg = P.green
      ic = P.green
    end
  else
    if tab.is_active then
      bg = P.blue
      fg = P.crust
      ic = P.crust
    elseif hover then
      bg = P.surface1
      fg = P.text
    end
  end

  return {
    { Background = { Color = P.mantle } },
    { Foreground = { Color = bg } },
    { Text = " " },
    { Background = { Color = bg } },
    { Foreground = { Color = ic } },
    { Text = icon .. " " },
    { Foreground = { Color = fg } },
    { Attribute = { Intensity = bold and "Bold" or "Normal" } },
    { Text = label },
    { Background = { Color = P.mantle } },
    { Foreground = { Color = bg } },
    { Text = "" },
  }
end)

-- Open new tabs from the "+" button in the home directory
wezterm.on("new-tab-button-click", function(window, pane, button, _default_action)
  if button == "Left" then
    window:perform_action(act.SpawnCommandInNewTab({ cwd = HOME }), pane)
    return false
  end
end)

-- ============================================================================
-- Custom Bottom Status Bars (Left: Workspace + AI + Modes | Right: Dev Telemetry)
-- ============================================================================
local function push_pill(cells, bg_col, fg_col, text, bold)
  table.insert(cells, { Background = { Color = P.mantle } })
  table.insert(cells, { Foreground = { Color = bg_col } })
  table.insert(cells, { Text = " " })
  table.insert(cells, { Background = { Color = bg_col } })
  table.insert(cells, { Foreground = { Color = fg_col } })
  if bold then
    table.insert(cells, { Attribute = { Intensity = "Bold" } })
  end
  table.insert(cells, { Text = text })
  if bold then
    table.insert(cells, { Attribute = { Intensity = "Normal" } })
  end
  table.insert(cells, { Background = { Color = P.mantle } })
  table.insert(cells, { Foreground = { Color = bg_col } })
  table.insert(cells, { Text = "" })
end

wezterm.on("update-status", function(window, pane)
  -- ---- LEFT STATUS: Workspace (if named) · AI Status Pill · Active Modes ----
  local left_cells = {}
  local ws = window:active_workspace()
  if ws and ws ~= "" and ws ~= "default" then
    push_pill(left_cells, P.mauve, P.crust, "󱂬 " .. ws, true)
  end

  -- Refresh real-time in-memory AI pane statuses across Antigravity, Claude, OpenCode & Gemini.
  -- Do NOT fall back to a stale _summary.json when live_ai.total == 0, so closed sessions never
  -- linger as ghost pills or override other tools.
  local summary = read_agy_summary()
  refresh_live_ai(summary)
  local ai = live_ai

  -- AI Status Pill (positioned on the left before the tabs — unified names & colors)
  if ai and (ai.total or 0) > 0 then
    local working = ai.working or 0
    local waiting = ai.waiting or 0
    local approval = ai.approval or 0
    local answer = ai.answer or 0
    local idle = ai.idle or 0
    local err = ai.error or 0
    local pill_bg = "#405d4e"
    local pill_fg = P.green
    local bold = false
    local icon = ai_tool_icon(ai.single_tool) .. " "
    local label = ""

    if err > 0 then
      pill_bg = P.red
      pill_fg = P.crust
      bold = true
      icon = "✗ "
      if err == 1 and ai.error_project then
        label = wezterm.truncate_right(ai.error_project, 14) .. ": error"
      else
        label = string.format("%d error", err)
      end
    elseif waiting > 0 then
      pill_bg = P.yellow
      pill_fg = P.crust
      bold = true
      icon = "󰂞 "
      local reason = ai.waiting_reason or (approval > 0 and "approval" or "answer")
      if waiting == 1 and working == 0 and ai.waiting_project then
        label = wezterm.truncate_right(ai.waiting_project, 14) .. ": " .. reason
      else
        local w_parts = {}
        if approval > 0 then
          table.insert(w_parts, string.format("%d approval", approval))
        end
        if answer > 0 then
          table.insert(w_parts, string.format("%d answer", answer))
        end
        if #w_parts == 0 then
          table.insert(w_parts, string.format("%d %s", waiting, reason))
        end
        if working > 0 then
          table.insert(w_parts, string.format("%d working", working))
        end
        label = table.concat(w_parts, " · ")
      end
    elseif working == 1 and ai.active_project then
      pill_bg = P.peach
      pill_fg = P.crust
      bold = true
      icon = ai_tool_icon(ai.active_tool) .. " "
      local st = ai.active_status or "working"
      label = wezterm.truncate_right(ai.active_project, 14) .. ": " .. st
    elseif working > 1 then
      pill_bg = P.peach
      pill_fg = P.crust
      bold = true
      label = idle > 0
        and string.format("%d working · %d idle", working, idle)
        or string.format("%d working", working)
    elseif idle == 1 and ai.idle_project then
      icon = ai_tool_icon(ai.idle_tool) .. " "
      local st = ai.idle_status or "idle"
      label = wezterm.truncate_right(ai.idle_project, 14) .. ": " .. st
    else
      label = string.format("%d idle", idle)
    end

    push_pill(left_cells, pill_bg, pill_fg, icon .. label, bold)
  end

  local key_table = window:active_key_table()
  if key_table then
    local label = key_table:gsub("_mode$", ""):upper()
    push_pill(left_cells, P.peach, P.crust, "󰌌 " .. label, true)
  end

  local tab = window:active_tab()
  if tab then
    for _, info in ipairs(tab:panes_with_info()) do
      if info.is_zoomed then
        push_pill(left_cells, P.yellow, P.crust, "󰁌 ZOOM", true)
        break
      end
    end
  end

  table.insert(left_cells, { Background = { Color = P.mantle } })
  table.insert(left_cells, { Text = " " })
  window:set_left_status(wezterm.format(left_cells))

  -- ---- RIGHT STATUS: Ports · Runtimes · CWD · Git · Battery · Clock ----
  local right_cells = {}
  local cwd = extract_cwd(pane)
  if ENABLE_PROBE then
    maybe_refresh_probe(cwd)
  end
  local probe = read_json_file(PROBE_STATE_PATH)

  -- 1. Listening local dev ports
  if probe and type(probe.ports) == "table" and #probe.ports > 0 then
    local shown = {}
    local limit = math.min(3, #probe.ports)
    for i = 1, limit do
      table.insert(shown, ":" .. tostring(probe.ports[i]))
    end
    local extra = #probe.ports > limit and (" +" .. tostring(#probe.ports - limit)) or ""
    push_pill(right_cells, P.surface0, P.teal, "󰒍 " .. table.concat(shown, " ") .. extra, false)
  end

  -- 2. Contextual active runtime versions (Python, Java, Node, Go, Rust)
  if probe and probe.cwd == cwd and type(probe.runtimes) == "table" and #probe.runtimes > 0 then
    for _, rt in ipairs(probe.runtimes) do
      if rt.icon and rt.version then
        push_pill(right_cells, P.surface0, runtime_color(rt.name), rt.icon .. " " .. rt.version, false)
      end
    end
  end

  -- 3. Current working directory
  local cwd_label = format_cwd(cwd, 32)
  if cwd_label ~= "" then
    push_pill(right_cells, P.surface0, P.blue, "󰉋 " .. cwd_label, false)
  end

  -- 4. Git branch + dirty/sync status for active pane
  if probe and probe.cwd == cwd and type(probe.git) == "table" and probe.git.branch then
    local g = probe.git
    local branch = wezterm.truncate_right(g.branch, 18)
    local indicators = {}
    local col = P.mauve
    if (g.dirty or 0) > 0 then
      table.insert(indicators, "*" .. tostring(g.dirty))
      col = P.peach
    end
    if (g.ahead or 0) > 0 then
      table.insert(indicators, "↑" .. tostring(g.ahead))
    end
    if (g.behind or 0) > 0 then
      table.insert(indicators, "↓" .. tostring(g.behind))
    end
    local suffix = #indicators > 0 and (" " .. table.concat(indicators, " ")) or ""
    push_pill(right_cells, P.surface0, col, " " .. branch .. suffix, false)
  end

  -- 5. Battery
  for _, b in ipairs(wezterm.battery_info()) do
    local pct = math.floor(b.state_of_charge * 100 + 0.5)
    local icon = "󰁹"
    local col = P.green
    if b.state == "Charging" then
      icon = "󰂄"
      col = P.sapphire
    elseif pct <= 20 then
      icon = "󰁻"
      col = P.red
    elseif pct <= 50 then
      icon = "󰁾"
      col = P.yellow
    end
    push_pill(right_cells, P.surface0, col, string.format("%s %d%%", icon, pct), false)
    break
  end

  -- 6. Clock
  push_pill(right_cells, P.surface1, P.text, "󰥔 " .. wezterm.strftime("%H:%M"), false)
  table.insert(right_cells, { Background = { Color = P.mantle } })
  table.insert(right_cells, { Text = " " })

  window:set_right_status(wezterm.format(right_cells))
end)

-- ============================================================================
-- Ctrl+Shift+C: 3-Pane Antigravity Engineering Cockpit (Same Tab)
--   Left (~60%)         : agy (Antigravity CLI)
--   Top-Right (~40%x65%): lazygit (if git repo) or plain shell
--   Bot-Right (~40%x35%): live Antigravity sessions & statuses dashboard
-- ============================================================================
local function launch_agy_cockpit(window, pane)
  local cwd = extract_cwd(pane)
  local in_git = is_git_repo(cwd)

  local top_right_opts = {
    direction = "Right",
    size = 0.40,
    cwd = cwd,
  }
  if in_git then
    top_right_opts.args = {
      "/bin/zsh",
      "-lc",
      "/opt/homebrew/bin/lazygit; exec /bin/zsh -l",
    }
  end

  local top_right = pane:split(top_right_opts)

  top_right:split({
    direction = "Bottom",
    size = 0.35,
    cwd = cwd,
    args = {
      "/bin/zsh",
      "-lc",
      "python3 " .. MONITOR_SCRIPT .. "; exec /bin/zsh -l",
    },
  })

  -- Mark this tab as a 3-pane cockpit tab (persists across config reloads)
  local tab = window:active_tab()
  if tab then
    wezterm.GLOBAL["cockpit_tab_" .. tostring(tab:tab_id())] = true
  end

  -- Launch agy cleanly in the left pane (wipe prior viewport & scrollback)
  pane:activate()
  local fg_proc = basename(pane:get_foreground_process_name() or ""):lower()
  if fg_proc == "zsh" or fg_proc == "bash" or fg_proc == "fish" or fg_proc == "sh" or fg_proc == "" then
    window:perform_action(act.ClearScrollback("ScrollbackAndViewport"), pane)
    pane:send_text("\x15 printf '\\033[2J\\033[3J\\033[H' && agy\r")
  end
end

local function launch_claude_cockpit(window, pane)
  local cwd = extract_cwd(pane)
  local in_git = is_git_repo(cwd)

  local top_right_opts = {
    direction = "Right",
    size = 0.40,
    cwd = cwd,
  }
  if in_git then
    top_right_opts.args = {
      "/bin/zsh",
      "-lc",
      "/opt/homebrew/bin/lazygit; exec /bin/zsh -l",
    }
  end

  local top_right = pane:split(top_right_opts)

  top_right:split({
    direction = "Bottom",
    size = 0.35,
    cwd = cwd,
    args = {
      "/bin/zsh",
      "-lc",
      "python3 " .. MONITOR_SCRIPT .. "; exec /bin/zsh -l",
    },
  })

  -- Mark this tab as a 3-pane cockpit tab
  local tab = window:active_tab()
  if tab then
    wezterm.GLOBAL["cockpit_tab_" .. tostring(tab:tab_id())] = true
  end

  -- Launch claude cleanly in the left pane (wipe prior viewport & scrollback)
  pane:activate()
  local fg_proc = basename(pane:get_foreground_process_name() or ""):lower()
  if fg_proc == "zsh" or fg_proc == "bash" or fg_proc == "fish" or fg_proc == "sh" or fg_proc == "" then
    window:perform_action(act.ClearScrollback("ScrollbackAndViewport"), pane)
    pane:send_text("\x15 printf '\\033[2J\\033[3J\\033[H' && claude\r")
  end
end

local function is_cockpit_tab(tab)
  if not tab then
    return false
  end
  local ok_panes, panes = pcall(function()
    return tab:panes()
  end)
  if not ok_panes or not panes or #panes < 2 then
    return false
  end
  local key = "cockpit_tab_" .. tostring(tab:tab_id())
  if wezterm.GLOBAL[key] == true then
    return true
  end
  for _, p in ipairs(panes) do
    local proc = basename(p:get_foreground_process_name() or ""):lower()
    local title = (p:get_title() or ""):lower()
    if
      proc == "antigravity"
      or proc == "agy"
      or proc == "lazygit"
      or proc == "claude"
      or proc == "opencode"
      or proc == "oc"
      or title:find("antigravity", 1, true)
      or title:find("ai-monitor", 1, true)
      or title:find("claude", 1, true)
      or title:find("opencode", 1, true)
    then
      return true
    end
  end
  return false
end

local function close_cockpit_or_send_ctrl_w(window, pane)
  local tab = window:active_tab()
  if is_cockpit_tab(tab) then
    wezterm.GLOBAL["cockpit_tab_" .. tostring(tab:tab_id())] = nil
    window:perform_action(act.CloseCurrentTab({ confirm = false }), pane)
  else
    window:perform_action(act.SendKey({ key = "w", mods = "CTRL" }), pane)
  end
end

local function close_cockpit_or_pane(window, pane)
  local tab = window:active_tab()
  if is_cockpit_tab(tab) then
    wezterm.GLOBAL["cockpit_tab_" .. tostring(tab:tab_id())] = nil
    window:perform_action(act.CloseCurrentTab({ confirm = false }), pane)
  else
    window:perform_action(act.CloseCurrentPane({ confirm = true }), pane)
  end
end

-- ============================================================================
-- Project / Workspace Fuzzy Switcher (~/dev + active workspaces)
-- ============================================================================
local function project_switcher(window, pane)
  local choices = {}
  local seen = {}

  -- Active workspaces first
  for _, name in ipairs(wezterm.mux.get_workspace_names()) do
    seen[name] = true
    table.insert(choices, {
      id = "ws:" .. name,
      label = "󱂬  " .. name .. "  (active workspace)",
    })
  end

  -- Directories inside ~/dev
  local ok, entries = pcall(wezterm.read_dir, DEV_DIR)
  if ok and entries then
    table.sort(entries)
    for _, fullpath in ipairs(entries) do
      local name = basename(fullpath)
      if not name:match("^%.") then
        local ok_dir = wezterm.run_child_process({ "/bin/test", "-d", fullpath })
        if ok_dir then
          table.insert(choices, {
            id = "dir:" .. fullpath,
            label = "󰉋  " .. name .. "  (" .. fullpath .. ")",
          })
        end
      end
    end
  end

  window:perform_action(
    act.InputSelector({
      title = "Switch Project / Workspace",
      fuzzy = true,
      fuzzy_description = "󰍉 Jump to workspace or ~/dev project: ",
      choices = choices,
      action = wezterm.action_callback(function(inner_win, inner_pane, id, _label)
        if not id then
          return
        end
        if id:sub(1, 3) == "ws:" then
          inner_win:perform_action(act.SwitchToWorkspace({ name = id:sub(4) }), inner_pane)
        elseif id:sub(1, 4) == "dir:" then
          local dir = id:sub(5)
          local name = basename(dir)
          inner_win:perform_action(
            act.SwitchToWorkspace({
              name = name,
              spawn = { cwd = dir },
            }),
            inner_pane
          )
        end
      end),
    }),
    pane
  )
end

-- ============================================================================
-- Hyperlinks & Quick Select
-- ============================================================================
config.hyperlink_rules = wezterm.default_hyperlink_rules()
-- Make file:line clickable (e.g., src/app.ts:42)
table.insert(config.hyperlink_rules, {
  regex = [[\b([a-zA-Z0-9_./-]+\.[a-zA-Z0-9]+):(\d+)\b]],
  format = "file://$1",
})

config.quick_select_patterns = {
  -- Git commit hashes (7-40 hex chars)
  "[0-9a-f]{7,40}",
  -- File paths with optional :line:col
  "[a-zA-Z0-9_./-]+\\.[a-zA-Z0-9]+(?::\\d+){0,2}",
  -- UUIDs
  "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
}

-- ============================================================================
-- Keybindings
-- ============================================================================
config.keys = {
  -- 3-Pane Antigravity Cockpit (same tab) & Ctrl+W to close all 3 panes at once
  { key = "A", mods = "CTRL|SHIFT", action = wezterm.action_callback(launch_agy_cockpit) },
  -- 3-Pane OpenCode Cockpit (same tab): opencode + lazygit + monitor
  { key = "O", mods = "CTRL|SHIFT", action = wezterm.action_callback(function(window, pane)
    local cwd = extract_cwd(pane)
    local in_git = is_git_repo(cwd)

    local top_right_opts = {
      direction = "Right",
      size = 0.40,
      cwd = cwd,
    }
    if in_git then
      top_right_opts.args = {
        "/bin/zsh",
        "-lc",
        "/opt/homebrew/bin/lazygit; exec /bin/zsh -l",
      }
    end

    local top_right = pane:split(top_right_opts)

    top_right:split({
      direction = "Bottom",
      size = 0.35,
      cwd = cwd,
      args = {
        "/bin/zsh",
        "-lc",
        "python3 " .. MONITOR_SCRIPT .. "; exec /bin/zsh -l",
      },
    })

    -- Mark this tab as a 3-pane cockpit tab
    local tab = window:active_tab()
    if tab then
      wezterm.GLOBAL["cockpit_tab_" .. tostring(tab:tab_id())] = true
    end

    pane:activate()
    window:perform_action(act.ClearScrollback("ScrollbackAndViewport"), pane)
    pane:send_text("\x15 printf '\\033[2J\\033[3J\\033[H' && opencode\r")
  end) },
  -- 3-Pane Claude Cockpit (same tab): claude + lazygit + monitor
  { key = "C", mods = "CTRL|SHIFT", action = wezterm.action_callback(launch_claude_cockpit) },
  { key = "w", mods = "CTRL", action = wezterm.action_callback(close_cockpit_or_send_ctrl_w) },

  -- Open standalone Antigravity Session Monitor in a bottom split
  {
    key = "M",
    mods = "CTRL|SHIFT",
    action = wezterm.action_callback(function(_win, pane)
      pane:split({
        direction = "Bottom",
        size = 0.30,
        args = { "/bin/zsh", "-lc", "python3 " .. MONITOR_SCRIPT .. "; exec /bin/zsh -l" },
      })
    end),
  },

  -- Fuzzy Project / Workspace Switcher
  { key = "P", mods = "CTRL|SHIFT", action = wezterm.action_callback(project_switcher) },
  { key = "p", mods = "CMD|SHIFT", action = wezterm.action_callback(project_switcher) },

  -- Quick Select (copy hashes, paths, URLs, UUIDs in 2 keystrokes)
  { key = "Space", mods = "CTRL|SHIFT", action = act.QuickSelect },

  -- New tab in home directory (~)
  { key = "t", mods = "CMD", action = act.SpawnCommandInNewTab({ cwd = HOME }) },
  { key = "T", mods = "CTRL|SHIFT", action = act.SpawnCommandInNewTab({ cwd = HOME }) },

  -- Splits (iTerm2-style muscle memory on macOS)
  { key = "d", mods = "CMD", action = act.SplitHorizontal({ domain = "CurrentPaneDomain" }) },
  { key = "d", mods = "CMD|SHIFT", action = act.SplitVertical({ domain = "CurrentPaneDomain" }) },
  { key = "w", mods = "CMD", action = wezterm.action_callback(close_cockpit_or_pane) },
  { key = "z", mods = "CMD|SHIFT", action = act.TogglePaneZoomState },

  -- Directional Pane Navigation
  { key = "LeftArrow",  mods = "CMD|OPT", action = act.ActivatePaneDirection("Left") },
  { key = "RightArrow", mods = "CMD|OPT", action = act.ActivatePaneDirection("Right") },
  { key = "UpArrow",    mods = "CMD|OPT", action = act.ActivatePaneDirection("Up") },
  { key = "DownArrow",  mods = "CMD|OPT", action = act.ActivatePaneDirection("Down") },
  { key = "H", mods = "CTRL|SHIFT", action = act.ActivatePaneDirection("Left") },
  { key = "L", mods = "CTRL|SHIFT", action = act.ActivatePaneDirection("Right") },
  { key = "K", mods = "CTRL|SHIFT", action = act.ActivatePaneDirection("Up") },
  { key = "J", mods = "CTRL|SHIFT", action = act.ActivatePaneDirection("Down") },

  -- Pane Resizing
  { key = "LeftArrow",  mods = "CMD|OPT|SHIFT", action = act.AdjustPaneSize({ "Left", 5 }) },
  { key = "RightArrow", mods = "CMD|OPT|SHIFT", action = act.AdjustPaneSize({ "Right", 5 }) },
  { key = "UpArrow",    mods = "CMD|OPT|SHIFT", action = act.AdjustPaneSize({ "Up", 3 }) },
  { key = "DownArrow",  mods = "CMD|OPT|SHIFT", action = act.AdjustPaneSize({ "Down", 3 }) },

  -- Clear scrollback + viewport (macOS standard)
  { key = "k", mods = "CMD", action = act.ClearScrollback("ScrollbackAndViewport") },

  -- Shift+Enter sends newline (helpful for multi-line prompts in agy)
  { key = "Enter", mods = "SHIFT", action = act.SendString("\x1b\r") },
}

return config

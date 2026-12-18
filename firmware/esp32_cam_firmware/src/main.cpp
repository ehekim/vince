/*
 * VINCE — 30 FPS Akıcı, Serin Uykulu, Kesin Öncelikli Wi-Fi & HTTP OTA ESP32-CAM Yazılımı
 *
 * Özellikler:
 * - Kesin Öncelikli Wi-Fi Motoru:
 *     1) NVS Özel Ağ (POST /wifi veya Seri WIFI_SET ile kaydedildiyse)
 *     2) Varsayılan 2.4 GHz Wi-Fi (src/wifi_secrets.h içinden okunur; şablon: wifi_secrets.example.h)
 * - 240 MHz CPU, OV5640 / OV2640, VGA (640x480), JPEG kalite 15, ~30 FPS, hmirror=1 (normal yön)
 * - Donanımsal 5 sn Serin Uyku (PWDN=HIGH) -> izleme yokken buz gibi kalır
 * - Otomatik IP Keşfi (UDP 4211) + Güvenlik Duvarına Takılmayan HTTP Push OTA (/ota & POST /update) + ArduinoOTA
 * - Kablosuz Wi-Fi Değiştirme (POST /wifi) + Seri Port (WIFI_SET:<ssid>\t<pass> / WIFI_CLEAR / PING)
 */

#include <Arduino.h>
#include <WiFi.h>
#include <WiFiUdp.h>
#include <ESPmDNS.h>
#include <ArduinoOTA.h>
#include <Update.h>
#include <Preferences.h>
#include "esp_camera.h"
#include "esp_http_server.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"

// ── 1) Kesin Öncelikli Wi-Fi & Otomatik IP Keşif Ayarları ───────────────────
static const char* MDNS_HOST         = "vince-cam";
static const uint16_t DISCOVERY_PORT = 4211;

#if __has_include("wifi_secrets.h")
#include "wifi_secrets.h"
#endif
#ifndef WIFI_DEFAULT_SSID
#define WIFI_DEFAULT_SSID "YOUR_WIFI_SSID"
#endif
#ifndef WIFI_DEFAULT_PASS
#define WIFI_DEFAULT_PASS "YOUR_WIFI_PASSWORD"
#endif

struct WifiCred {
  const char* ssid;
  const char* pass;
};

static const WifiCred DEFAULT_WIFIS[] = {
  {WIFI_DEFAULT_SSID, WIFI_DEFAULT_PASS},
};
static const int DEFAULT_WIFI_COUNT = (int)(sizeof(DEFAULT_WIFIS) / sizeof(DEFAULT_WIFIS[0]));

static Preferences prefs;
static String custom_ssid = "";
static String custom_pass = "";
static WiFiUDP discoveryUdp;
static bool discovery_started = false;
static uint32_t last_wifi_try_ms = 0;
static volatile bool wifi_switch_pending = false;
static String serial_buf;

// ── 2) 30 FPS Akış & Otomatik Uyku Ayarları ─────────────────────────────────
static const framesize_t CAM_FRAME_SIZE = FRAMESIZE_VGA;
static const int CAM_JPEG_QUALITY       = 15;
static const uint32_t FRAME_INTERVAL_MS = 33;
static const uint32_t IDLE_SLEEP_MS     = 5000;

#define PWDN_GPIO_NUM     32
#define RESET_GPIO_NUM    -1
#define XCLK_GPIO_NUM      0
#define SIOD_GPIO_NUM     26
#define SIOC_GPIO_NUM     27
#define Y9_GPIO_NUM       35
#define Y8_GPIO_NUM       34
#define Y7_GPIO_NUM       39
#define Y6_GPIO_NUM       36
#define Y5_GPIO_NUM       21
#define Y4_GPIO_NUM       19
#define Y3_GPIO_NUM       18
#define Y2_GPIO_NUM        5
#define VSYNC_GPIO_NUM    25
#define HREF_GPIO_NUM     23
#define PCLK_GPIO_NUM     22
#define FLASH_LED_GPIO     4

#define PART_BOUNDARY "123456789000000000000987654321"
static const char* STREAM_CONTENT_TYPE = "multipart/x-mixed-replace;boundary=" PART_BOUNDARY;
static const char* STREAM_BOUNDARY     = "\r\n--" PART_BOUNDARY "\r\n";
static const char* STREAM_PART         = "Content-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n";

static httpd_handle_t ctrl_httpd   = nullptr;
static httpd_handle_t stream_httpd = nullptr;
static SemaphoreHandle_t cam_mutex = nullptr;

static volatile bool cam_awake          = false;
static volatile bool stream_active      = false;
static volatile uint32_t last_use_ms    = 0;
static volatile bool ota_reboot_pending = false;
static volatile uint32_t ota_reboot_at  = 0;
static uint16_t detected_pid            = 0;

static void load_custom_wifi() {
  prefs.begin("vince_cam", true);
  custom_ssid = prefs.getString("ssid", "");
  custom_pass = prefs.getString("pass", "");
  prefs.end();
  custom_ssid.trim();
}

static bool connect_to_ssid(const char* ssid, const char* pass, uint32_t timeout_ms = 6500) {
  if (!ssid || ssid[0] == '\0') return false;
  Serial.printf("[WIFI] Baglaniliyor: %s\n", ssid);
  WiFi.disconnect(false, false);
  delay(40);
  WiFi.begin(ssid, pass);
  uint32_t t0 = millis();
  while (WiFi.status() != WL_CONNECTED && (millis() - t0) < timeout_ms) {
    delay(100);
  }
  return WiFi.status() == WL_CONNECTED;
}

static bool connect_priority_wifi() {
  if (custom_ssid.length() > 0) {
    if (connect_to_ssid(custom_ssid.c_str(), custom_pass.c_str(), 6000)) {
      return true;
    }
  }
  return connect_to_ssid(DEFAULT_WIFIS[0].ssid, DEFAULT_WIFIS[0].pass, 7000);
}

static void save_custom_wifi(const String& ssid, const String& pass) {
  String s = ssid;
  s.trim();
  prefs.begin("vince_cam", false);
  prefs.putString("ssid", s);
  prefs.putString("pass", pass);
  prefs.end();
  custom_ssid = s;
  custom_pass = pass;
  wifi_switch_pending = true;
}

static String url_decode(const String& s) {
  String out;
  out.reserve(s.length());
  for (size_t i = 0; i < s.length(); i++) {
    char c = s[i];
    if (c == '+') {
      out += ' ';
    } else if (c == '%' && i + 2 < s.length()) {
      auto hex = [](char ch) -> int {
        if (ch >= '0' && ch <= '9') return ch - '0';
        if (ch >= 'a' && ch <= 'f') return 10 + (ch - 'a');
        if (ch >= 'A' && ch <= 'F') return 10 + (ch - 'A');
        return 0;
      };
      out += (char)((hex(s[i + 1]) << 4) | hex(s[i + 2]));
      i += 2;
    } else {
      out += c;
    }
  }
  return out;
}

static String extract_field(const String& body, const String& key) {
  // 1) JSON format: "key":"val"
  String q = "\"" + key + "\"";
  int pos = body.indexOf(q);
  if (pos >= 0) {
    int col = body.indexOf(':', pos + q.length());
    if (col >= 0) {
      int q1 = body.indexOf('"', col + 1);
      if (q1 >= 0) {
        int q2 = body.indexOf('"', q1 + 1);
        if (q2 > q1) return body.substring(q1 + 1, q2);
      }
    }
  }
  // 2) Form format: key=val&...
  String fk = key + "=";
  int fp = body.indexOf(fk);
  if (fp >= 0) {
    int start = fp + fk.length();
    int amp = body.indexOf('&', start);
    return url_decode(amp >= 0 ? body.substring(start, amp) : body.substring(start));
  }
  return "";
}

static void camera_power_off_locked() {
  if (cam_awake) {
    esp_camera_deinit();
    cam_awake = false;
  }
  pinMode(PWDN_GPIO_NUM, OUTPUT);
  digitalWrite(PWDN_GPIO_NUM, HIGH);
  Serial.println("[UYKU] Kamera sensoru kapatildi (serin bekleme).");
}

static bool camera_power_on_locked() {
  if (cam_awake) {
    last_use_ms = millis();
    return true;
  }

  pinMode(PWDN_GPIO_NUM, OUTPUT);
  digitalWrite(PWDN_GPIO_NUM, HIGH);
  delay(40);
  digitalWrite(PWDN_GPIO_NUM, LOW);
  delay(260);

  const int xclk_candidates[] = {20000000, 16000000, 10000000};
  for (int xi = 0; xi < 3; xi++) {
    camera_config_t config = {};
    config.ledc_channel = LEDC_CHANNEL_0;
    config.ledc_timer   = LEDC_TIMER_0;
    config.pin_d0       = Y2_GPIO_NUM;
    config.pin_d1       = Y3_GPIO_NUM;
    config.pin_d2       = Y4_GPIO_NUM;
    config.pin_d3       = Y5_GPIO_NUM;
    config.pin_d4       = Y6_GPIO_NUM;
    config.pin_d5       = Y7_GPIO_NUM;
    config.pin_d6       = Y8_GPIO_NUM;
    config.pin_d7       = Y9_GPIO_NUM;
    config.pin_xclk     = XCLK_GPIO_NUM;
    config.pin_pclk     = PCLK_GPIO_NUM;
    config.pin_vsync    = VSYNC_GPIO_NUM;
    config.pin_href     = HREF_GPIO_NUM;
    config.pin_sccb_sda = SIOD_GPIO_NUM;
    config.pin_sccb_scl = SIOC_GPIO_NUM;
    config.pin_pwdn     = -1;
    config.pin_reset    = RESET_GPIO_NUM;
    config.xclk_freq_hz = xclk_candidates[xi];
    config.pixel_format = PIXFORMAT_JPEG;
    config.frame_size   = CAM_FRAME_SIZE;
    config.jpeg_quality = CAM_JPEG_QUALITY;
    config.fb_location  = psramFound() ? CAMERA_FB_IN_PSRAM : CAMERA_FB_IN_DRAM;
    config.fb_count     = psramFound() ? 2 : 1;
    config.grab_mode    = psramFound() ? CAMERA_GRAB_LATEST : CAMERA_GRAB_WHEN_EMPTY;

    if (esp_camera_init(&config) == ESP_OK) {
      sensor_t* s = esp_camera_sensor_get();
      if (s) {
        detected_pid = s->id.PID;
        s->set_hmirror(s, 1);
        s->set_brightness(s, 0);
        s->set_contrast(s, 1);
        s->set_saturation(s, 0);
        s->set_whitebal(s, 1);
        s->set_exposure_ctrl(s, 1);
        s->set_gain_ctrl(s, 1);
      }
      camera_fb_t* warmup = esp_camera_fb_get();
      if (warmup) esp_camera_fb_return(warmup);

      cam_awake = true;
      last_use_ms = millis();
      Serial.printf("[UYANDI] Kamera hazir (PID=0x%04X, XCLK=%d Hz)\n", detected_pid, xclk_candidates[xi]);
      return true;
    }
    esp_camera_deinit();
    delay(80);
  }

  digitalWrite(PWDN_GPIO_NUM, HIGH);
  Serial.println("[HATA] Kamera uyandirilamadi!");
  return false;
}

static esp_err_t stream_handler(httpd_req_t* req) {
  if (xSemaphoreTake(cam_mutex, pdMS_TO_TICKS(4000)) != pdTRUE) {
    httpd_resp_send_500(req);
    return ESP_FAIL;
  }
  bool ok = camera_power_on_locked();
  if (ok) stream_active = true;
  xSemaphoreGive(cam_mutex);

  if (!ok) {
    httpd_resp_send_500(req);
    return ESP_FAIL;
  }

  esp_err_t res = httpd_resp_set_type(req, STREAM_CONTENT_TYPE);
  if (res != ESP_OK) {
    stream_active = false;
    last_use_ms = millis();
    return res;
  }

  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store, no-cache, must-revalidate");

  char part_buf[64];
  uint32_t last_frame_ms = 0;

  while (true) {
    uint32_t now_ms = millis();
    if (last_frame_ms > 0 && (now_ms - last_frame_ms) < FRAME_INTERVAL_MS) {
      delay(FRAME_INTERVAL_MS - (now_ms - last_frame_ms));
    }
    last_frame_ms = millis();

    if (xSemaphoreTake(cam_mutex, pdMS_TO_TICKS(1000)) != pdTRUE) {
      continue;
    }
    camera_fb_t* fb = cam_awake ? esp_camera_fb_get() : nullptr;
    last_use_ms = millis();
    if (!fb) {
      xSemaphoreGive(cam_mutex);
      delay(40);
      continue;
    }

    size_t hlen = snprintf(part_buf, sizeof(part_buf), STREAM_PART, fb->len);
    res = httpd_resp_send_chunk(req, STREAM_BOUNDARY, strlen(STREAM_BOUNDARY));
    if (res == ESP_OK) res = httpd_resp_send_chunk(req, part_buf, hlen);
    if (res == ESP_OK) res = httpd_resp_send_chunk(req, (const char*)fb->buf, fb->len);

    esp_camera_fb_return(fb);
    xSemaphoreGive(cam_mutex);

    if (res != ESP_OK) break;
  }

  stream_active = false;
  last_use_ms = millis();
  return res;
}

static esp_err_t capture_handler(httpd_req_t* req) {
  if (xSemaphoreTake(cam_mutex, pdMS_TO_TICKS(4000)) != pdTRUE) {
    httpd_resp_send_500(req);
    return ESP_FAIL;
  }
  if (!camera_power_on_locked()) {
    xSemaphoreGive(cam_mutex);
    httpd_resp_send_500(req);
    return ESP_FAIL;
  }
  camera_fb_t* fb = esp_camera_fb_get();
  last_use_ms = millis();
  if (!fb) {
    xSemaphoreGive(cam_mutex);
    httpd_resp_send_500(req);
    return ESP_FAIL;
  }
  httpd_resp_set_type(req, "image/jpeg");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
  esp_err_t res = httpd_resp_send(req, (const char*)fb->buf, fb->len);
  esp_camera_fb_return(fb);
  xSemaphoreGive(cam_mutex);
  return res;
}

static esp_err_t status_handler(httpd_req_t* req) {
  char json[320];
  String ip = WiFi.localIP().toString();
  snprintf(
      json,
      sizeof(json),
      "{\"ok\":true,\"host\":\"%s.local\",\"ip\":\"%s\",\"ssid\":\"%s\",\"rssi\":%d,"
      "\"stream\":\"http://%s:81/stream\",\"ota\":\"http://%s/ota\","
      "\"fps_limit\":%.1f,\"cpu_mhz\":%u,\"camera_awake\":%s,\"pid\":\"0x%04X\"}",
      MDNS_HOST,
      ip.c_str(),
      WiFi.SSID().c_str(),
      (int)WiFi.RSSI(),
      ip.c_str(),
      ip.c_str(),
      1000.0f / (float)FRAME_INTERVAL_MS,
      (unsigned)getCpuFrequencyMhz(),
      cam_awake ? "true" : "false",
      detected_pid);
  httpd_resp_set_type(req, "application/json");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
  return httpd_resp_send(req, json, strlen(json));
}

static esp_err_t wifi_handler(httpd_req_t* req) {
  char buf[256] = {0};
  int len = req->content_len;
  if (len <= 0 || len >= (int)sizeof(buf)) {
    httpd_resp_set_type(req, "application/json");
    return httpd_resp_send(req, "{\"ok\":false,\"message\":\"Gecersiz istek\"}", HTTPD_RESP_USE_STRLEN);
  }
  int r = httpd_req_recv(req, buf, len);
  if (r <= 0) {
    httpd_resp_set_type(req, "application/json");
    return httpd_resp_send(req, "{\"ok\":false,\"message\":\"Veri okunamadi\"}", HTTPD_RESP_USE_STRLEN);
  }
  buf[r] = '\0';
  String body(buf);
  String new_ssid = extract_field(body, "ssid");
  String new_pass = extract_field(body, "password");
  if (new_pass.length() == 0) new_pass = extract_field(body, "pass");
  new_ssid.trim();
  if (new_ssid.length() == 0) {
    httpd_resp_set_type(req, "application/json");
    return httpd_resp_send(req, "{\"ok\":false,\"message\":\"SSID bos\"}", HTTPD_RESP_USE_STRLEN);
  }
  save_custom_wifi(new_ssid, new_pass);
  httpd_resp_set_type(req, "application/json");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
  return httpd_resp_send(req, "{\"ok\":true,\"message\":\"Wi-Fi kaydedildi, geciliyor\"}", HTTPD_RESP_USE_STRLEN);
}

static esp_err_t ota_page_handler(httpd_req_t* req) {
  static const char* html =
      "<!doctype html><html><head><meta charset='utf-8'><title>Vince CAM OTA</title></head>"
      "<body style='font-family:monospace;background:#111;color:#eee;padding:24px'>"
      "<h2>VINCE CAM — Kablosuz OTA (ESP32-CAM)</h2>"
      "<input id='f' type='file' accept='.bin'> "
      "<button onclick='go()'>Firmware Yukle</button>"
      "<pre id='s'></pre>"
      "<script>async function go(){const f=document.getElementById('f').files[0];if(!f)return;"
      "const s=document.getElementById('s');s.textContent='Yukleniyor...';"
      "const r=await fetch('/update',{method:'POST',body:f});"
      "s.textContent=await r.text();}</script></body></html>";
  httpd_resp_set_type(req, "text/html");
  return httpd_resp_send(req, html, strlen(html));
}

static esp_err_t ota_update_handler(httpd_req_t* req) {
  if (req->content_len <= 0) {
    httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "EMPTY_BODY");
    return ESP_FAIL;
  }

  stream_active = false;
  if (xSemaphoreTake(cam_mutex, pdMS_TO_TICKS(2000)) == pdTRUE) {
    camera_power_off_locked();
    xSemaphoreGive(cam_mutex);
  }

  uint8_t* buf = (uint8_t*)malloc(4096);
  if (!buf) {
    httpd_resp_send_500(req);
    return ESP_FAIL;
  }

  if (!Update.begin((size_t)req->content_len)) {
    free(buf);
    Update.printError(Serial);
    httpd_resp_send_500(req);
    return ESP_FAIL;
  }

  size_t remaining = (size_t)req->content_len;
  while (remaining > 0) {
    size_t to_read = remaining > 4096 ? 4096 : remaining;
    int received = httpd_req_recv(req, (char*)buf, to_read);
    if (received == HTTPD_SOCK_ERR_TIMEOUT) continue;
    if (received <= 0) {
      Update.abort();
      free(buf);
      httpd_resp_send_500(req);
      return ESP_FAIL;
    }
    if (Update.write(buf, (size_t)received) != (size_t)received) {
      Update.abort();
      free(buf);
      httpd_resp_send_500(req);
      return ESP_FAIL;
    }
    remaining -= (size_t)received;
  }

  free(buf);
  if (!Update.end(true)) {
    Update.printError(Serial);
    httpd_resp_send_500(req);
    return ESP_FAIL;
  }

  httpd_resp_set_type(req, "text/plain");
  httpd_resp_send(req, "OK,OTA_SUCCESS_REBOOTING\n", strlen("OK,OTA_SUCCESS_REBOOTING\n"));
  ota_reboot_pending = true;
  ota_reboot_at = millis() + 400;
  return ESP_OK;
}

static void start_servers() {
  httpd_config_t ctrl_cfg    = HTTPD_DEFAULT_CONFIG();
  ctrl_cfg.server_port       = 80;
  ctrl_cfg.ctrl_port         = 32768;
  ctrl_cfg.stack_size        = 8192;
  ctrl_cfg.recv_wait_timeout = 15;
  ctrl_cfg.max_uri_handlers  = 8;

  httpd_uri_t capture_uri = {"/capture", HTTP_GET, capture_handler, nullptr};
  httpd_uri_t status_uri  = {"/status", HTTP_GET, status_handler, nullptr};
  httpd_uri_t wifi_uri    = {"/wifi", HTTP_POST, wifi_handler, nullptr};
  httpd_uri_t ota_uri     = {"/ota", HTTP_GET, ota_page_handler, nullptr};
  httpd_uri_t update_uri  = {"/update", HTTP_POST, ota_update_handler, nullptr};
  if (httpd_start(&ctrl_httpd, &ctrl_cfg) == ESP_OK) {
    httpd_register_uri_handler(ctrl_httpd, &capture_uri);
    httpd_register_uri_handler(ctrl_httpd, &status_uri);
    httpd_register_uri_handler(ctrl_httpd, &wifi_uri);
    httpd_register_uri_handler(ctrl_httpd, &ota_uri);
    httpd_register_uri_handler(ctrl_httpd, &update_uri);
  }

  httpd_config_t strm_cfg = HTTPD_DEFAULT_CONFIG();
  strm_cfg.server_port    = 81;
  strm_cfg.ctrl_port      = 32769;

  httpd_uri_t stream_uri = {"/stream", HTTP_GET, stream_handler, nullptr};
  if (httpd_start(&stream_httpd, &strm_cfg) == ESP_OK) {
    httpd_register_uri_handler(stream_httpd, &stream_uri);
  }
}

void setup() {
  setCpuFrequencyMhz(240);
  Serial.begin(115200);
  delay(150);

  pinMode(FLASH_LED_GPIO, OUTPUT);
  digitalWrite(FLASH_LED_GPIO, LOW);
  pinMode(PWDN_GPIO_NUM, OUTPUT);
  digitalWrite(PWDN_GPIO_NUM, HIGH);

  cam_mutex = xSemaphoreCreateMutex();
  if (xSemaphoreTake(cam_mutex, pdMS_TO_TICKS(3000)) == pdTRUE) {
    camera_power_on_locked();
    camera_power_off_locked();
    xSemaphoreGive(cam_mutex);
  }

  WiFi.persistent(false);
  WiFi.setAutoReconnect(true);
  WiFi.mode(WIFI_STA);
  WiFi.setTxPower(WIFI_POWER_15dBm);
  WiFi.setSleep(false);
  load_custom_wifi();

  uint32_t t0 = millis();
  while (!connect_priority_wifi()) {
    delay(500);
    if (millis() - t0 > 35000) {
      Serial.println("Wi-Fi zaman asimi, yeniden baslatiliyor...");
      ESP.restart();
    }
  }

  if (MDNS.begin(MDNS_HOST)) {
    MDNS.addService("http", "tcp", 80);
  }
  discoveryUdp.begin(DISCOVERY_PORT);
  discovery_started = true;
  ArduinoOTA.setHostname(MDNS_HOST);
  ArduinoOTA.setMdnsEnabled(false);
  ArduinoOTA.setRebootOnSuccess(true);
  ArduinoOTA.onStart([]() {
    stream_active = false;
    if (xSemaphoreTake(cam_mutex, pdMS_TO_TICKS(1500)) == pdTRUE) {
      camera_power_off_locked();
      xSemaphoreGive(cam_mutex);
    }
  });
  ArduinoOTA.begin();
  Serial.printf("SSID:%s | CPU:%uMHz | IP Akis: http://%s:81/stream | OTA: http://%s/ota\n",
                WiFi.SSID().c_str(),
                (unsigned)getCpuFrequencyMhz(),
                WiFi.localIP().toString().c_str(),
                WiFi.localIP().toString().c_str());

  start_servers();
}

void loop() {
  if (ota_reboot_pending && (int32_t)(millis() - ota_reboot_at) >= 0) {
    ESP.restart();
  }

  if (wifi_switch_pending) {
    wifi_switch_pending = false;
    delay(250);
    WiFi.disconnect(false, false);
    last_wifi_try_ms = 0;
  }

  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == '\r') continue;
    if (c == '\n') {
      serial_buf.trim();
      if (serial_buf.equalsIgnoreCase("PING")) {
        Serial.printf("PONG,VINCE_CAM,OTA:80,IP:%s,SSID:%s\n",
                      WiFi.localIP().toString().c_str(), WiFi.SSID().c_str());
      } else if (serial_buf.equalsIgnoreCase("WIFI_CLEAR")) {
        prefs.begin("vince_cam", false);
        prefs.remove("ssid");
        prefs.remove("pass");
        prefs.end();
        custom_ssid = "";
        custom_pass = "";
        wifi_switch_pending = true;
        Serial.println("OK,WIFI_CLEARED");
      } else if (serial_buf.startsWith("WIFI_SET:")) {
        String p = serial_buf.substring(9);
        int sep = p.indexOf('\t');
        String ns = (sep >= 0) ? p.substring(0, sep) : p;
        String np = (sep >= 0) ? p.substring(sep + 1) : "";
        save_custom_wifi(ns, np);
        Serial.println("OK,WIFI_SAVED:" + ns);
      }
      serial_buf = "";
    } else if (serial_buf.length() < 128) {
      serial_buf += c;
    }
  }

  if (cam_awake && !stream_active && (millis() - last_use_ms) >= IDLE_SLEEP_MS) {
    if (xSemaphoreTake(cam_mutex, pdMS_TO_TICKS(500)) == pdTRUE) {
      if (cam_awake && !stream_active && (millis() - last_use_ms) >= IDLE_SLEEP_MS) {
        camera_power_off_locked();
      }
      xSemaphoreGive(cam_mutex);
    }
  }

  if (WiFi.status() == WL_CONNECTED) {
    ArduinoOTA.handle();
  }

  if (discovery_started && WiFi.status() == WL_CONNECTED) {
    int pktLen = discoveryUdp.parsePacket();
    if (pktLen > 0) {
      char pkt[64];
      int n = discoveryUdp.read(pkt, sizeof(pkt) - 1);
      if (n > 0) {
        pkt[n] = '\0';
        String req = String(pkt);
        req.trim();
        if (req.equalsIgnoreCase("PING") || req.equalsIgnoreCase("VINCE_CAM_DISCOVER")) {
          String ip = WiFi.localIP().toString();
          String rep = "PONG,VINCE_CAM,OTA:80,IP:" + ip + ",SSID:" + WiFi.SSID() +
                       ",STREAM:http://" + ip + ":81/stream\n";
          discoveryUdp.beginPacket(discoveryUdp.remoteIP(), discoveryUdp.remotePort());
          discoveryUdp.print(rep);
          discoveryUdp.endPacket();
        }
      }
    }
  }

  if (WiFi.status() != WL_CONNECTED) {
    uint32_t now_ms = millis();
    if (last_wifi_try_ms == 0 || (now_ms - last_wifi_try_ms) >= 3500) {
      last_wifi_try_ms = now_ms;
      if (connect_priority_wifi()) {
        MDNS.end();
        if (MDNS.begin(MDNS_HOST)) {
          MDNS.addService("http", "tcp", 80);
        }
        if (!discovery_started) {
          discoveryUdp.begin(DISCOVERY_PORT);
          discovery_started = true;
        }
        ArduinoOTA.end();
        ArduinoOTA.begin();
        Serial.printf("Wi-Fi yenilendi (%s): http://%s:81/stream\n",
                      WiFi.SSID().c_str(),
                      WiFi.localIP().toString().c_str());
      }
    }
  }
  delay(10);
}

/*
 * VINCE — ESP32-C3 SuperMini Kablosuz (Wi-Fi UDP 4210) + USB Seri + HTTP OTA Motor Kontrol Yazılımı
 *
 * ESP32-C3 SuperMini Güvenli Motor Pinleri:
 *   - Sol Motor : GPIO 4 (ileri) | GPIO 5 (geri)
 *   - Sağ Motor : GPIO 6 (ileri) | GPIO 7 (geri)
 *   - Kafa Servo: GPIO 10 (50 Hz 14-bit PWM, saat yönü düzeltilmiş, 45°..90° mekanik kilit, 90° açılış)
 *
 * İletişim & Konfor Özellikleri:
 * - Kesin Öncelikli Wi-Fi Motoru:
 *     1) NVS Özel Ağ (WIFI_SET / POST /wifi ile kaydedildiyse)
 *     2) Varsayılan 2.4 GHz Wi-Fi (src/wifi_secrets.h içinden okunur; şablon: wifi_secrets.example.h)
 * - Düşük gecikmeli UDP (Port 4210, ~5-14 ms) + Native USB Seri (115200 baud)
 * - Güvenlik duvarına takılmayan HTTP Push OTA (http://<IP>:8080/ ve POST /update) + ArduinoOTA
 * - Güvenlik: Açılışta motor pinleri LOW, 5 sn watchdog, S acil dur, H,OFF tork serbest.
 */

#include <Arduino.h>
#include <WiFi.h>
#include <WiFiUdp.h>
#include <ESPmDNS.h>
#include <ArduinoOTA.h>
#include <WebServer.h>
#include <Update.h>
#include <Preferences.h>

// ── 1) Motor & Servo Pinleri ────────────────────────────────────────────────
#if defined(CONFIG_IDF_TARGET_ESP32C3)
static const int PIN_LEFT_FWD  = 4;
static const int PIN_LEFT_REV  = 5;
static const int PIN_RIGHT_FWD = 6;
static const int PIN_RIGHT_REV = 7;
static const int PIN_SERVO     = 10;
static const char* PINS_STR    = "4-5-6-7-S10";
#else
static const int PIN_LEFT_FWD  = 33;
static const int PIN_LEFT_REV  = 25;
static const int PIN_RIGHT_FWD = 26;
static const int PIN_RIGHT_REV = 27;
static const int PIN_SERVO     = 13;
static const char* PINS_STR    = "33-25-26-27-S13";
#endif

static const bool INVERT_LEFT  = true;
static const bool INVERT_RIGHT = true;
static const bool INVERT_SERVO = true;

static const uint32_t PWM_FREQ_HZ    = 1000;
static const uint8_t  PWM_RES_BITS   = 8;
static const uint32_t SERVO_FREQ_HZ  = 50;
static const uint8_t  SERVO_RES_BITS = 14;
static const uint32_t SERVO_MIN_US   = 500;
static const uint32_t SERVO_MAX_US   = 2500;
static const int      SERVO_LIM_MIN  = 45;   // 0° kesinlikle yasak — donanımsal alt sınır 45°
static const int      SERVO_LIM_MAX  = 90;   // 90° = tam dik / göz teması / açılış konumu
// Yumuşak yarı-hız servo rampası (~117 derece/sn -> 10 ms'de 13 us darbe adımı, sarsıntısız 14-bit akış)
static uint32_t       servo_step_us_per_10ms = 13;
static const uint32_t MAX_DUR_MS     = 5000;
static int cur_servo_angle           = 90;
static uint32_t cur_servo_pulse_us   = 0;
static uint32_t target_servo_pulse_us = 0;
static bool servo_enabled            = true;
static uint32_t last_servo_tick_ms   = 0;

// ── 2) Kesin Öncelikli Wi-Fi & Ağ Ayarları ──────────────────────────────────
static const char* MDNS_HOST        = "vince-robot";
static const uint16_t UDP_PORT      = 4210;
static const uint16_t HTTP_OTA_PORT = 8080;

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

static WiFiUDP udp;
static WebServer otaServer(HTTP_OTA_PORT);
static Preferences prefs;
static String custom_ssid = "";
static String custom_pass = "";

static bool wifi_ready         = false;
static bool ota_ready          = false;
static bool http_ota_started   = false;
static bool ota_reboot_pending = false;
static uint32_t ota_reboot_at  = 0;
static uint32_t last_wifi_try_ms = 0;
static String serial_buf;

// ── 3) Otomatik Durdurma (Watchdog) Zamanlayıcısı ───────────────────────────
static bool motor_running     = false;
static uint32_t motor_stop_at = 0;

static void set_channel(int pin_fwd, int pin_rev, int speed, bool invert) {
  if (invert) speed = -speed;
  if (speed > 255) speed = 255;
  if (speed < -255) speed = -255;

  if (speed > 0) {
    ledcWrite(pin_rev, 0);
    ledcWrite(pin_fwd, (uint32_t)speed);
  } else if (speed < 0) {
    ledcWrite(pin_fwd, 0);
    ledcWrite(pin_rev, (uint32_t)(-speed));
  } else {
    ledcWrite(pin_fwd, 0);
    ledcWrite(pin_rev, 0);
  }
}

static uint32_t angle_to_pulse_us(int angle) {
  if (angle < SERVO_LIM_MIN) angle = SERVO_LIM_MIN;
  if (angle > SERVO_LIM_MAX) angle = SERVO_LIM_MAX;
  int phys_angle = INVERT_SERVO ? (180 - angle) : angle;
  return SERVO_MIN_US + ((uint32_t)phys_angle * (SERVO_MAX_US - SERVO_MIN_US)) / 180UL;
}

static void write_servo_pulse_us(uint32_t pulse_us) {
  uint32_t max_duty = (1UL << SERVO_RES_BITS) - 1UL;
  uint32_t duty = (pulse_us * max_duty) / 20000UL;
  ledcWrite(PIN_SERVO, duty);
}

static void set_servo_angle(int angle, bool immediate = false) {
  if (angle < SERVO_LIM_MIN) angle = SERVO_LIM_MIN;
  if (angle > SERVO_LIM_MAX) angle = SERVO_LIM_MAX;
  cur_servo_angle = angle;
  target_servo_pulse_us = angle_to_pulse_us(angle);
  servo_enabled = true;
  if (immediate || cur_servo_pulse_us == 0) {
    cur_servo_pulse_us = target_servo_pulse_us;
    write_servo_pulse_us(cur_servo_pulse_us);
  }
}

static void update_servo_ramp() {
  if (!servo_enabled || cur_servo_pulse_us == target_servo_pulse_us) return;
  uint32_t now = millis();
  if ((now - last_servo_tick_ms) < 10) return;
  last_servo_tick_ms = now;

  if (cur_servo_pulse_us < target_servo_pulse_us) {
    uint32_t diff = target_servo_pulse_us - cur_servo_pulse_us;
    cur_servo_pulse_us += (diff > servo_step_us_per_10ms) ? servo_step_us_per_10ms : diff;
  } else {
    uint32_t diff = cur_servo_pulse_us - target_servo_pulse_us;
    cur_servo_pulse_us -= (diff > servo_step_us_per_10ms) ? servo_step_us_per_10ms : diff;
  }
  write_servo_pulse_us(cur_servo_pulse_us);
}

static void stop_motors() {
  ledcWrite(PIN_LEFT_FWD, 0);
  ledcWrite(PIN_LEFT_REV, 0);
  ledcWrite(PIN_RIGHT_FWD, 0);
  ledcWrite(PIN_RIGHT_REV, 0);
  motor_running = false;
}

static void drive_motors(int left, int right, uint32_t duration_ms) {
  if (duration_ms == 0) {
    stop_motors();
    return;
  }
  if (duration_ms > MAX_DUR_MS) duration_ms = MAX_DUR_MS;
  set_channel(PIN_LEFT_FWD, PIN_LEFT_REV, left, INVERT_LEFT);
  set_channel(PIN_RIGHT_FWD, PIN_RIGHT_REV, right, INVERT_RIGHT);
  motor_running = (left != 0 || right != 0);
  motor_stop_at = millis() + duration_ms;
}

static void load_custom_wifi() {
  prefs.begin("vince_robot", true);
  custom_ssid = prefs.getString("ssid", "");
  custom_pass = prefs.getString("pass", "");
  prefs.end();
  custom_ssid.trim();
}

static bool connect_to_ssid(const char* ssid, const char* pass, uint32_t timeout_ms = 6000) {
  if (!ssid || ssid[0] == '\0') return false;
  Serial.printf("[WIFI] Baglaniliyor: %s\n", ssid);
  WiFi.disconnect(false, false);
  delay(40);
  WiFi.begin(ssid, pass);
  uint32_t t0 = millis();
  while (WiFi.status() != WL_CONNECTED && (millis() - t0) < timeout_ms) {
    if (motor_running && (int32_t)(millis() - motor_stop_at) >= 0) {
      stop_motors();
    }
    delay(80);
  }
  return WiFi.status() == WL_CONNECTED;
}

// Yalnızca NVS özel ağı (varsa) veya varsayılan Wi-Fi ağına doğrudan hızlı bağlanır
static bool connect_priority_wifi() {
  if (custom_ssid.length() > 0) {
    if (connect_to_ssid(custom_ssid.c_str(), custom_pass.c_str(), 6000)) {
      return true;
    }
  }
  return connect_to_ssid(DEFAULT_WIFIS[0].ssid, DEFAULT_WIFIS[0].pass, 7000);
}

static String save_and_switch_wifi(const String& new_ssid, const String& new_pass) {
  String s = new_ssid;
  s.trim();
  if (s.length() == 0) return "ERR,EMPTY_SSID";
  prefs.begin("vince_robot", false);
  prefs.putString("ssid", s);
  prefs.putString("pass", new_pass);
  prefs.end();
  custom_ssid = s;
  custom_pass = new_pass;
  WiFi.disconnect(false, false);
  wifi_ready = false;
  last_wifi_try_ms = 0;
  return "OK,WIFI_SAVED:" + s;
}

static String process_command(String raw) {
  raw.trim();
  if (raw.length() == 0) return "";

  if (raw.equalsIgnoreCase("S") || raw.equalsIgnoreCase("STOP") || raw.startsWith("<DUR")) {
    stop_motors();
    return "OK";
  }

  if (raw.equalsIgnoreCase("PING") || raw.equalsIgnoreCase("VINCE_ROBOT_DISCOVER")) {
    String ip = (WiFi.status() == WL_CONNECTED) ? WiFi.localIP().toString() : "NO_WIFI";
    String ssid = (WiFi.status() == WL_CONNECTED) ? WiFi.SSID() : "";
    return "PONG,VINCE_ROBOT,PINS:" + String(PINS_STR) + ",SERVO:" + String(cur_servo_angle) +
           ",OTA:8080,IP:" + ip + ",SSID:" + ssid;
  }

  if (raw.equalsIgnoreCase("REBOOT")) {
    stop_motors();
    Serial.println("OK,REBOOTING");
    delay(80);
    ESP.restart();
    return "OK";
  }

  if (raw.equalsIgnoreCase("WIFI_CLEAR")) {
    prefs.begin("vince_robot", false);
    prefs.remove("ssid");
    prefs.remove("pass");
    prefs.end();
    custom_ssid = "";
    custom_pass = "";
    WiFi.disconnect(false, false);
    wifi_ready = false;
    last_wifi_try_ms = 0;
    return "OK,WIFI_CLEARED";
  }

  if (raw.startsWith("WIFI_SET:")) {
    String payload = raw.substring(9);
    int sep = payload.indexOf('\t');
    String new_ssid = (sep >= 0) ? payload.substring(0, sep) : payload;
    String new_pass = (sep >= 0) ? payload.substring(sep + 1) : "";
    return save_and_switch_wifi(new_ssid, new_pass);
  }

  if (raw.equalsIgnoreCase("TEST")) {
    set_channel(PIN_LEFT_FWD, PIN_LEFT_REV, 170, INVERT_LEFT);
    set_channel(PIN_RIGHT_FWD, PIN_RIGHT_REV, 0, INVERT_RIGHT);
    delay(400);
    stop_motors();
    delay(350);
    set_channel(PIN_LEFT_FWD, PIN_LEFT_REV, 0, INVERT_LEFT);
    set_channel(PIN_RIGHT_FWD, PIN_RIGHT_REV, 170, INVERT_RIGHT);
    delay(400);
    stop_motors();
    return "OK,TEST_DONE";
  }

  if (raw.startsWith("SERVO_SPEED:")) {
    int stp = raw.substring(12).toInt();
    if (stp < 3 || stp > 200) return "ERR,SPEED";
    servo_step_us_per_10ms = (uint32_t)stp;
    return "OK,SERVO_SPEED:" + String(servo_step_us_per_10ms);
  }

  if (raw.startsWith("H,") || raw.startsWith("h,")) {
    String arg = raw.substring(2);
    arg.trim();
    if (arg.equalsIgnoreCase("OFF")) {
      servo_enabled = false;
      ledcWrite(PIN_SERVO, 0);
      return "OK,H:OFF";
    }
    int angle = arg.toInt();
    if (angle < 0 || angle > 180) return "ERR,ANGLE";
    set_servo_angle(angle, false);
    return "OK,H:" + String(cur_servo_angle);
  }

  if (raw.startsWith("M,") || raw.startsWith("m,")) {
    int c1 = raw.indexOf(',');
    int c2 = raw.indexOf(',', c1 + 1);
    int c3 = raw.indexOf(',', c2 + 1);
    if (c1 < 0 || c2 < 0 || c3 < 0) return "ERR,FORMAT";
    int left  = raw.substring(c1 + 1, c2).toInt();
    int right = raw.substring(c2 + 1, c3).toInt();
    long dur  = raw.substring(c3 + 1).toInt();
    if (left < -255 || left > 255 || right < -255 || right > 255 || dur <= 0 || dur > (long)MAX_DUR_MS) {
      return "ERR,RANGE";
    }
    drive_motors(left, right, (uint32_t)dur);
    return "OK";
  }

  return "ERR,UNKNOWN";
}

static void setup_http_ota() {
  if (http_ota_started) return;

  otaServer.on("/", HTTP_GET, []() {
    static const char* html =
        "<!doctype html><html><head><meta charset='utf-8'><title>Vince Robot OTA</title></head>"
        "<body style='font-family:monospace;background:#111;color:#eee;padding:24px'>"
        "<h2>VINCE ROBOT — Kablosuz OTA & Wi-Fi (ESP32-C3)</h2>"
        "<form method='POST' action='/update' enctype='multipart/form-data'>"
        "<input type='file' name='firmware' accept='.bin' required> "
        "<button type='submit'>Firmware Yukle</button></form>"
        "<hr style='margin:20px 0;border-color:#333'>"
        "<form method='POST' action='/wifi'>"
        "<input name='ssid' placeholder='Wi-Fi SSID' required> "
        "<input name='password' placeholder='Sifre' type='password'> "
        "<button type='submit'>Wi-Fi Kaydet & Baglan</button></form></body></html>";
    otaServer.send(200, "text/html", html);
  });

  otaServer.on("/status", HTTP_GET, []() {
    String json = "{\"ok\":true,\"device\":\"vince-robot\",\"pins\":\"" + String(PINS_STR) +
                  "\",\"servo\":" + String(cur_servo_angle) +
                  ",\"ip\":\"" + WiFi.localIP().toString() +
                  "\",\"ssid\":\"" + WiFi.SSID() +
                  "\",\"rssi\":" + String(WiFi.RSSI()) +
                  ",\"ota_port\":" + String(HTTP_OTA_PORT) + "}";
    otaServer.send(200, "application/json", json);
  });

  otaServer.on("/wifi", HTTP_POST, []() {
    String new_ssid = otaServer.arg("ssid");
    String new_pass = otaServer.arg("password");
    if (new_pass.length() == 0 && otaServer.hasArg("pass")) {
      new_pass = otaServer.arg("pass");
    }
    String res = save_and_switch_wifi(new_ssid, new_pass);
    bool ok = res.startsWith("OK");
    otaServer.send(ok ? 200 : 400, "application/json",
                   ok ? "{\"ok\":true,\"message\":\"Wi-Fi kaydedildi, geciliyor\"}"
                      : "{\"ok\":false,\"message\":\"Gecersiz SSID\"}");
  });

  otaServer.on(
      "/update",
      HTTP_POST,
      []() {
        bool ok = !Update.hasError();
        otaServer.sendHeader("Connection", "close");
        otaServer.send(ok ? 200 : 500, "text/plain",
                       ok ? "OK,OTA_SUCCESS_REBOOTING\n" : "ERR,OTA_FAILED\n");
        if (ok) {
          ota_reboot_pending = true;
          ota_reboot_at = millis() + 350;
        }
      },
      []() {
        HTTPUpload& upload = otaServer.upload();
        if (upload.status == UPLOAD_FILE_START) {
          stop_motors();
          ledcWrite(PIN_SERVO, 0);
          Serial.printf("[HTTP-OTA] Basliyor: %s\n", upload.filename.c_str());
          if (!Update.begin(UPDATE_SIZE_UNKNOWN)) {
            Update.printError(Serial);
          }
        } else if (upload.status == UPLOAD_FILE_WRITE) {
          if (Update.write(upload.buf, upload.currentSize) != upload.currentSize) {
            Update.printError(Serial);
          }
        } else if (upload.status == UPLOAD_FILE_END) {
          if (Update.end(true)) {
            Serial.printf("[HTTP-OTA] Tamamlandi: %u byte\n", (unsigned)upload.totalSize);
          } else {
            Update.printError(Serial);
          }
        } else if (upload.status == UPLOAD_FILE_ABORTED) {
          Update.abort();
          Serial.println("[HTTP-OTA] Iptal edildi");
        }
      });

  otaServer.begin();
  http_ota_started = true;
}

void setup() {
  const int pins[4] = {PIN_LEFT_FWD, PIN_LEFT_REV, PIN_RIGHT_FWD, PIN_RIGHT_REV};
  for (int i = 0; i < 4; i++) {
    pinMode(pins[i], OUTPUT);
    digitalWrite(pins[i], LOW);
    ledcAttach(pins[i], PWM_FREQ_HZ, PWM_RES_BITS);
    ledcWrite(pins[i], 0);
  }

  Serial.begin(115200);
  delay(400);
  ledcAttach(PIN_SERVO, SERVO_FREQ_HZ, SERVO_RES_BITS);
  set_servo_angle(90, true);  // Açılır açılmaz doğrudan 90° göz teması konumuna kalk!
  Serial.printf("READY,VINCE_ROBOT,PINS:%s\n", PINS_STR);

  WiFi.persistent(false);
  WiFi.setAutoReconnect(true);
  WiFi.mode(WIFI_STA);
#if defined(CONFIG_IDF_TARGET_ESP32C3)
  WiFi.setTxPower(WIFI_POWER_8_5dBm);
#endif
  WiFi.setSleep(false);
  load_custom_wifi();
  last_wifi_try_ms = 0;
}

void loop() {
  if (ota_reboot_pending && (int32_t)(millis() - ota_reboot_at) >= 0) {
    ESP.restart();
  }

  update_servo_ramp();

  if (motor_running && (int32_t)(millis() - motor_stop_at) >= 0) {
    stop_motors();
  }

  if (WiFi.status() == WL_CONNECTED) {
    if (!wifi_ready) {
      wifi_ready = true;
      udp.begin(UDP_PORT);
      MDNS.end();
      if (MDNS.begin(MDNS_HOST)) {
        MDNS.addService("vince-robot", "udp", UDP_PORT);
      }
      if (ota_ready) {
        ArduinoOTA.end();
        ota_ready = false;
      }
      ArduinoOTA.setHostname(MDNS_HOST);
      ArduinoOTA.setMdnsEnabled(false);
      ArduinoOTA.setRebootOnSuccess(true);
      ArduinoOTA.onStart([]() {
        stop_motors();
        ledcWrite(PIN_SERVO, 0);
      });
      ArduinoOTA.begin();
      ota_ready = true;
      setup_http_ota();
      Serial.printf("WIFI_OK,%s,%u,%s,HTTP_OTA:%u\n",
                    WiFi.localIP().toString().c_str(),
                    (unsigned)UDP_PORT,
                    WiFi.SSID().c_str(),
                    (unsigned)HTTP_OTA_PORT);
    }
  } else {
    if (wifi_ready) {
      wifi_ready = false;
      udp.stop();
      if (ota_ready) {
        ArduinoOTA.end();
        ota_ready = false;
      }
      Serial.println("WIFI_LOST");
    }
    uint32_t now_ms = millis();
    if (!motor_running && (last_wifi_try_ms == 0 || (now_ms - last_wifi_try_ms) >= 3500)) {
      last_wifi_try_ms = now_ms;
      connect_priority_wifi();
    }
  }

  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == '\r') continue;
    if (c == '\n') {
      String reply = process_command(serial_buf);
      serial_buf = "";
      if (reply.length() > 0) Serial.println(reply);
    } else if (serial_buf.length() < 128) {
      serial_buf += c;
    }
  }

  if (wifi_ready) {
    if (ota_ready) ArduinoOTA.handle();
    if (http_ota_started) otaServer.handleClient();
    int pktLen = udp.parsePacket();
    if (pktLen > 0) {
      char pkt[128];
      int n = udp.read(pkt, sizeof(pkt) - 1);
      if (n > 0) {
        pkt[n] = '\0';
        String reply = process_command(String(pkt));
        if (reply.length() > 0) {
          udp.beginPacket(udp.remoteIP(), udp.remotePort());
          udp.print(reply);
          udp.print("\n");
          udp.endPacket();
        }
      }
    }
  }

  delay(1);
}

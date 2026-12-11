#include <Adafruit_Fingerprint.h>
#include <SoftwareSerial.h>
#include <Keypad.h>

// ============================================================
// DBVS - ARDUINO UNO
// Fingerprint sensor: R307S (existing, working connection)
// R307S TXD -> Arduino D11 (SoftwareSerial RX)
// R307S RXD -> Arduino D10 (SoftwareSerial TX)
// ============================================================

SoftwareSerial fingerSerial(11, 10);
Adafruit_Fingerprint finger = Adafruit_Fingerprint(&fingerSerial);

// ============================================================
// 4x4 KEYPAD CONNECTION (kept exactly as supplied)
// Keypad wire labels -> Arduino pins:
// 8 -> D2, 7 -> D3, 6 -> D4, 5 -> D5,
// 4 -> D6, 3 -> D7, 2 -> D8, 1 -> D9
// Rows: D9, D8, D7, D6
// Cols: D5, D4, D3, D2
// ============================================================

const byte ROWS = 4;
const byte COLS = 4;

char keys[ROWS][COLS] = {
  {'1', '2', '3', 'A'},
  {'4', '5', '6', 'B'},
  {'7', '8', '9', 'C'},
  {'*', '0', '#', 'D'}
};

// byte rowPins[ROWS] = {9, 8, 7, 6};
// byte colPins[COLS] = {5, 4, 3, 2};

byte rowPins[ROWS] = {2, 3, 4, 5};
byte colPins[COLS] = {6, 7, 8, 9};

Keypad keypad = Keypad(makeKeymap(keys), rowPins, colPins, ROWS, COLS);

// VERIFY is handled non-blockingly so keypad input remains responsive
// while a voter is being asked to place a finger.
bool verifyInProgress = false;

// ============================================================
// SETUP
// ============================================================

void setup() {
  Serial.begin(9600);
  Serial.setTimeout(50);

  finger.begin(57600);
  delay(1000);

  if (finger.verifyPassword()) {
    Serial.println("READY");
  } else {
    Serial.println("SENSOR_ERROR");
  }
}

// ============================================================
// MAIN LOOP
// ============================================================

void loop() {
  handleSerialCommands();
  handleKeypad();
  handleFingerprintVerification();
}

// ============================================================
// SERIAL COMMAND HANDLER
// Existing Python commands are preserved:
// STATUS
// ENROLL:<id>
// DELETE:<id>
// VERIFY
// Additional command: CANCEL_VERIFY
// ============================================================

void handleSerialCommands() {
  if (!Serial.available()) {
    return;
  }

  String command = Serial.readStringUntil('\n');
  command.trim();

  if (command.length() == 0) {
    return;
  }

  if (command == "STATUS") {
    if (finger.verifyPassword()) {
      Serial.println("SENSOR_OK");
    } else {
      Serial.println("SENSOR_ERROR");
    }
  }
  else if (command.startsWith("ENROLL:")) {
    if (verifyInProgress) {
      Serial.println("BUSY");
      return;
    }

    int id = command.substring(7).toInt();
    if (id < 1 || id > 127) {
      Serial.println("INVALID_ID");
    } else {
      enrollFingerprint(id);
    }
  }
  else if (command.startsWith("DELETE:")) {
    if (verifyInProgress) {
      Serial.println("BUSY");
      return;
    }

    int id = command.substring(7).toInt();
    if (id < 1 || id > 127) {
      Serial.println("INVALID_ID");
    } else {
      deleteFingerprint(id);
    }
  }
  else if (command == "VERIFY") {
    if (verifyInProgress) {
      Serial.println("VERIFY_ALREADY_RUNNING");
    } else {
      verifyInProgress = true;
      Serial.println("PLACE_FINGER");
    }
  }
  else if (command == "CANCEL_VERIFY") {
    if (verifyInProgress) {
      verifyInProgress = false;
      Serial.println("VERIFY_CANCELLED");
    } else {
      Serial.println("VERIFY_NOT_RUNNING");
    }
  }
  else {
    Serial.println("UNKNOWN_COMMAND");
  }
}

// ============================================================
// KEYPAD HANDLER
// Sends one serial event for every key press:
// KEY:1, KEY:3, KEY:*, KEY:#, etc.
// Pressing * during fingerprint verification cancels that attempt.
// ============================================================

void handleKeypad() {
  char key = keypad.getKey();

  if (!key) {
    return;
  }

  Serial.print("KEY:");
  Serial.println(key);

  if (key == '*' && verifyInProgress) {
    verifyInProgress = false;
    Serial.println("VERIFY_CANCELLED");
  }
}

// ============================================================
// NON-BLOCKING FINGERPRINT VERIFICATION
// Python starts this operation by sending VERIFY.
// The main loop continues polling the keypad while waiting.
// On NO_MATCH, Python may send VERIFY again for another attempt.
// ============================================================

void handleFingerprintVerification() {
  if (!verifyInProgress) {
    return;
  }

  int p = finger.getImage();

  if (p == FINGERPRINT_NOFINGER) {
    return;
  }

  if (p == FINGERPRINT_PACKETRECIEVEERR) {
    verifyInProgress = false;
    Serial.println("COMMUNICATION_ERROR");
    return;
  }

  if (p == FINGERPRINT_IMAGEFAIL) {
    verifyInProgress = false;
    Serial.println("IMAGE_ERROR");
    return;
  }

  if (p != FINGERPRINT_OK) {
    return;
  }

  Serial.println("IMAGE_TAKEN");

  p = finger.image2Tz();
  if (p != FINGERPRINT_OK) {
    verifyInProgress = false;
    Serial.println("IMAGE_CONVERSION_ERROR");
    return;
  }

  p = finger.fingerFastSearch();
  verifyInProgress = false;

  if (p == FINGERPRINT_OK) {
    Serial.print("MATCH:");
    Serial.print(finger.fingerID);
    Serial.print(":");
    Serial.println(finger.confidence);
  }
  else if (p == FINGERPRINT_NOTFOUND) {
    Serial.println("NO_MATCH");
  }
  else if (p == FINGERPRINT_PACKETRECIEVEERR) {
    Serial.println("COMMUNICATION_ERROR");
  }
  else {
    Serial.println("VERIFY_ERROR");
  }
}

// ============================================================
// ENROLL FINGERPRINT
// Original enrollment workflow preserved.
// ============================================================

void enrollFingerprint(int id) {
  int p = -1;

  Serial.print("ENROLL_START:");
  Serial.println(id);

  // FIRST SCAN
  Serial.println("PLACE_FINGER");
  while (p != FINGERPRINT_OK) {
    p = finger.getImage();

    if (p == FINGERPRINT_NOFINGER) {
      delay(100);
      continue;
    }
    if (p == FINGERPRINT_PACKETRECIEVEERR) {
      Serial.println("COMMUNICATION_ERROR");
      return;
    }
    if (p == FINGERPRINT_IMAGEFAIL) {
      Serial.println("IMAGE_ERROR");
      return;
    }
    if (p != FINGERPRINT_OK) {
      delay(100);
      continue;
    }
  }

  Serial.println("IMAGE_TAKEN");

  p = finger.image2Tz(1);
  if (p != FINGERPRINT_OK) {
    Serial.println("IMAGE_CONVERSION_ERROR");
    return;
  }

  // Check whether this fingerprint is already stored.
  Serial.println("CHECKING_DUPLICATE");
  p = finger.fingerFastSearch();

  if (p == FINGERPRINT_OK) {
    Serial.print("DUPLICATE:");
    Serial.println(finger.fingerID);
    return;
  }
  if (p == FINGERPRINT_PACKETRECIEVEERR) {
    Serial.println("COMMUNICATION_ERROR");
    return;
  }

  Serial.println("FINGERPRINT_NEW");

  // Wait for the finger to be removed.
  Serial.println("REMOVE_FINGER");
  delay(1000);
  p = finger.getImage();
  while (p != FINGERPRINT_NOFINGER) {
    p = finger.getImage();
    delay(100);
  }

  // SECOND SCAN
  Serial.println("PLACE_SAME_FINGER");
  p = -1;

  while (p != FINGERPRINT_OK) {
    p = finger.getImage();

    if (p == FINGERPRINT_NOFINGER) {
      delay(100);
      continue;
    }
    if (p == FINGERPRINT_PACKETRECIEVEERR) {
      Serial.println("COMMUNICATION_ERROR");
      return;
    }
    if (p == FINGERPRINT_IMAGEFAIL) {
      Serial.println("IMAGE_ERROR");
      return;
    }
    if (p != FINGERPRINT_OK) {
      delay(100);
      continue;
    }
  }

  Serial.println("IMAGE_TAKEN");

  p = finger.image2Tz(2);
  if (p != FINGERPRINT_OK) {
    Serial.println("IMAGE_CONVERSION_ERROR");
    return;
  }

  // CREATE MODEL
  Serial.println("CREATING_MODEL");
  p = finger.createModel();

  if (p == FINGERPRINT_ENROLLMISMATCH) {
    Serial.println("FINGER_MISMATCH");
    return;
  }
  if (p != FINGERPRINT_OK) {
    Serial.println("MODEL_ERROR");
    return;
  }

  // STORE MODEL
  Serial.print("STORING:");
  Serial.println(id);

  p = finger.storeModel(id);

  if (p == FINGERPRINT_OK) {
    Serial.print("ENROLL_SUCCESS:");
    Serial.println(id);
  }
  else if (p == FINGERPRINT_BADLOCATION) {
    Serial.println("BAD_LOCATION");
  }
  else if (p == FINGERPRINT_FLASHERR) {
    Serial.println("FLASH_ERROR");
  }
  else {
    Serial.println("STORE_ERROR");
  }
}

// ============================================================
// DELETE FINGERPRINT
// Original delete workflow preserved.
// ============================================================

void deleteFingerprint(int id) {
  Serial.print("DELETE_START:");
  Serial.println(id);

  uint8_t p = finger.deleteModel(id);

  if (p == FINGERPRINT_OK) {
    Serial.print("DELETE_SUCCESS:");
    Serial.println(id);
  }
  else if (p == FINGERPRINT_BADLOCATION) {
    Serial.println("BAD_LOCATION");
  }
  else {
    Serial.println("DELETE_ERROR");
  }
}

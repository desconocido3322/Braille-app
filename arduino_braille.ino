#include <Arduino.h>

const uint8_t START = 0xAA;

#define ARDUINO_ID 1 // <-- cambia a 1/2/3 según la placa

const uint8_t DOTS0[6] = {2, 3, 4, 5, 6, 7};
const uint8_t DOTS1[6] = {8, 9, 10, 11, 12, 13};

static inline void setCell(const uint8_t pins[6], uint8_t bits)
{
    for (int i = 0; i < 6; i++)
    {
        bool on = (bits >> i) & 0x01;
        digitalWrite(pins[i], on ? HIGH : LOW);
    }
}

static inline void allOff()
{
    setCell(DOTS0, 0);
    setCell(DOTS1, 0);
}

void setup()
{
    Serial.begin(115200);
    for (int i = 0; i < 6; i++)
    {
        pinMode(DOTS0[i], OUTPUT);
        pinMode(DOTS1[i], OUTPUT);
    }
    allOff();

    Serial.print("ID=");
    Serial.print(ARDUINO_ID);
    Serial.println(",TYPE=BRAILLE");
}

void loop()
{
    // Comando ASCII: ID?
    if (Serial.available() >= 3)
    {
        if (Serial.peek() == 'I')
        {
            String line = Serial.readStringUntil('\n');
            line.trim();
            if (line == "ID?")
            {
                Serial.print("ID=");
                Serial.print(ARDUINO_ID);
                Serial.println(",TYPE=BRAILLE");
            }
            return;
        }
    }

    // Binario: [0xAA][bits0][bits1][chk]
    if (Serial.available() < 4)
        return;

    uint8_t b0 = Serial.read();
    if (b0 != START)
        return;

    while (Serial.available() < 3)
    {
    }
    uint8_t bits0 = Serial.read();
    uint8_t bits1 = Serial.read();
    uint8_t chk = Serial.read();

    uint8_t expected = (uint8_t)((START + bits0 + bits1) & 0xFF);
    if (chk == expected)
    {
        setCell(DOTS0, bits0);
        setCell(DOTS1, bits1);
    }
}

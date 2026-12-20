package org.callofrecomp;
import java.util.Locale;

public final class UiTextTest {
    public static void main(String[] args) {
        if (!UiText.pick(Locale.forLanguageTag("es-MX"), "Jugar", "Play").equals("Jugar"))
            throw new AssertionError("Spanish devices of any region must get Spanish text");
        if (!UiText.pick(Locale.US, "Jugar", "Play").equals("Play"))
            throw new AssertionError("English devices must get English text");
        if (!UiText.pick(Locale.forLanguageTag("ru"), "Jugar", "Play").equals("Play")
                || !UiText.pick(Locale.forLanguageTag("pt-BR"), "Jugar", "Play").equals("Play"))
            throw new AssertionError("Languages without a translation must fall back to English");
        if (!UiText.pick(null, "Jugar", "Play").equals("Play"))
            throw new AssertionError("A missing locale must fall back to English");
        Locale previous = Locale.getDefault();
        try {
            Locale.setDefault(Locale.forLanguageTag("es-ES"));
            if (!UiText.t("Jugar", "Play").equals("Jugar"))
                throw new AssertionError("t() must follow the device default locale");
            Locale.setDefault(Locale.UK);
            if (!UiText.t("Jugar", "Play").equals("Play"))
                throw new AssertionError("t() must follow a locale change");
        } finally { Locale.setDefault(previous); }
    }
}

package org.callofrecomp;

import java.util.Locale;

/** App text: Spanish when the device language is Spanish, English otherwise. */
final class UiText {
    private UiText() { }
    static boolean spanish(Locale locale) {
        return locale != null && "es".equals(locale.getLanguage());
    }
    static String pick(Locale locale, String es, String en) {
        return spanish(locale) ? es : en;
    }
    static String t(String es, String en) {
        return pick(Locale.getDefault(), es, en);
    }
}

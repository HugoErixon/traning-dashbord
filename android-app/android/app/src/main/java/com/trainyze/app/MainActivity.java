package com.trainyze.app;

import android.content.res.Configuration;
import android.graphics.Color;
import android.os.Bundle;
import android.view.View;
import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;
import androidx.core.view.WindowInsetsControllerCompat;
import com.getcapacitor.BridgeActivity;

/**
 * Trainyzes Android-skal. Webbappen (trainyze.com/app/) har ingen viewport-fit=cover och
 * hanterar därför inte säkra ytor själv. Android 15+ ritar alltid kant till kant, så här
 * flyttas WebViewen in från status- och navigationsfältet. Fälten får sidans theme-color,
 * som följer telefonens ljusa/mörka läge precis som på iPhone.
 */
public class MainActivity extends BridgeActivity {
    private static final int LIGHT = Color.parseColor("#F2F6FC");
    private static final int DARK = Color.parseColor("#0A1220");

    private View container;

    @Override
    public void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        View webView = getBridge().getWebView();
        container = (View) webView.getParent();
        ViewCompat.setOnApplyWindowInsetsListener(container, (v, insets) -> {
            Insets safe = insets.getInsets(
                WindowInsetsCompat.Type.systemBars()
                    | WindowInsetsCompat.Type.displayCutout()
                    | WindowInsetsCompat.Type.ime());
            v.setPadding(safe.left, safe.top, safe.right, safe.bottom);
            return WindowInsetsCompat.CONSUMED;
        });
        applyBarColors(getResources().getConfiguration());
        ViewCompat.requestApplyInsets(container);
    }

    @Override
    public void onConfigurationChanged(Configuration newConfig) {
        super.onConfigurationChanged(newConfig);
        applyBarColors(newConfig);
    }

    private void applyBarColors(Configuration config) {
        boolean dark = (config.uiMode & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES;
        int color = dark ? DARK : LIGHT;
        getWindow().getDecorView().setBackgroundColor(color);
        container.setBackgroundColor(color);
        getBridge().getWebView().setBackgroundColor(color);
        WindowInsetsControllerCompat bars =
            WindowCompat.getInsetsController(getWindow(), getWindow().getDecorView());
        bars.setAppearanceLightStatusBars(!dark);
        bars.setAppearanceLightNavigationBars(!dark);
    }
}

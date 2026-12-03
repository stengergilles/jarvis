package org.gstenger.jarvis;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.database.ContentObserver;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.CalendarContract;
import android.provider.ContactsContract;
import android.provider.Telephony;

/**
 * Petit pont Java pour les événements Android que PyJNIus ne peut pas
 * enregistrer directement (ContentObserver et BroadcastReceiver).
 *
 * Le callback Python ne doit jamais faire de travail lourd : il planifie
 * seulement une synchronisation du cache personnel.
 */
public class JarvisEventBridge {
    public interface Listener {
        void onEvent(String source);
    }

    private final Context context;
    private final Listener listener;
    private final Handler handler;
    private final BroadcastReceiver smsReceiver;
    private final ContentObserver contactsObserver;
    private final ContentObserver eventsObserver;
    private final ContentObserver smsObserver;
    private boolean started = false;

    public JarvisEventBridge(Context context, Listener listener) {
        this.context = context.getApplicationContext();
        this.listener = listener;
        this.handler = new Handler(Looper.getMainLooper());

        this.smsReceiver = new BroadcastReceiver() {
            @Override
            public void onReceive(Context ctx, Intent intent) {
                if (intent == null) {
                    return;
                }
                if ("android.provider.Telephony.SMS_RECEIVED".equals(intent.getAction())) {
                    notifyListener("sms");
                }
            }
        };

        this.contactsObserver = new ContentObserver(handler) {
            @Override
            public void onChange(boolean selfChange) {
                notifyListener("contacts");
            }

            @Override
            public void onChange(boolean selfChange, Uri uri) {
                notifyListener("contacts");
            }
        };

        this.eventsObserver = new ContentObserver(handler) {
            @Override
            public void onChange(boolean selfChange) {
                notifyListener("events");
            }

            @Override
            public void onChange(boolean selfChange, Uri uri) {
                notifyListener("events");
            }
        };

        this.smsObserver = new ContentObserver(handler) {
            @Override
            public void onChange(boolean selfChange) {
                notifyListener("sms");
            }

            @Override
            public void onChange(boolean selfChange, Uri uri) {
                notifyListener("sms");
            }
        };
    }

    private void notifyListener(String source) {
        try {
            listener.onEvent(source);
        } catch (Throwable ignored) {
            // Un callback Python ne doit jamais faire tomber le thread Android.
        }
    }

    public void start() {
        if (started) {
            return;
        }

        boolean registered = false;
        IntentFilter filter = new IntentFilter(
            "android.provider.Telephony.SMS_RECEIVED"
        );
        try {
            if (Build.VERSION.SDK_INT >= 33) {
                context.registerReceiver(
                    smsReceiver,
                    filter,
                    Context.RECEIVER_EXPORTED
                );
            } else {
                context.registerReceiver(smsReceiver, filter);
            }
            registered = true;
        } catch (Throwable ignored) {
            // Le receveur SMS peut être refusé sans RECEIVE_SMS ; les
            // observers de contenu restent utiles.
        }

        try {
            context.getContentResolver().registerContentObserver(
                ContactsContract.Contacts.CONTENT_URI,
                true,
                contactsObserver
            );
            registered = true;
        } catch (Throwable ignored) {
        }

        try {
            context.getContentResolver().registerContentObserver(
                CalendarContract.Events.CONTENT_URI,
                true,
                eventsObserver
            );
            registered = true;
        } catch (Throwable ignored) {
        }

        try {
            context.getContentResolver().registerContentObserver(
                Telephony.Sms.CONTENT_URI,
                true,
                smsObserver
            );
            registered = true;
        } catch (Throwable ignored) {
        }

        if (!registered) {
            throw new RuntimeException("aucun déclencheur Android enregistré");
        }
        started = true;
    }

    public void stop() {
        if (!started) {
            return;
        }
        try {
            context.unregisterReceiver(smsReceiver);
        } catch (Throwable ignored) {
        }
        try {
            context.getContentResolver().unregisterContentObserver(
                contactsObserver
            );
        } catch (Throwable ignored) {
        }
        try {
            context.getContentResolver().unregisterContentObserver(
                eventsObserver
            );
        } catch (Throwable ignored) {
        }
        try {
            context.getContentResolver().unregisterContentObserver(
                smsObserver
            );
        } catch (Throwable ignored) {
        }
        started = false;
    }
}

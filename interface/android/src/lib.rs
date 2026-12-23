//! The MoaWee interface on Android. The page is the desktop app's (`../ui`) and so is the code that talks to
//! the server (`../src/serveur.rs`); only the way they reach each other changes: Tauri's commands become
//! numbered requests, answered in JSON.

#[path = "../../src/serveur.rs"]
pub mod serveur;

use base64::{engine::general_purpose::STANDARD, Engine};
use reqwest::Client;
use serde_json::{json, Value};

/// Carries out a request of the page. `dire` receives each piece of a streamed answer.
pub async fn repondre(
    client: &Client,
    commande: &str,
    demande: &Value,
    mut dire: impl FnMut(Value),
) -> Result<Value, String> {
    let texte = |nom: &str| demande[nom].as_str().unwrap_or_default().to_string();
    let corps = || Some(demande["corps"].clone()).filter(|c| !c.is_null());
    match commande {
        "appel" => {
            let jeton = demande["jeton"].as_str().map(str::to_string);
            let (serveur, cible) = (texte("serveur"), texte("cible"));
            let (methode, chemin) = (texte("methode"), texte("chemin"));
            serveur::appeler(client, &serveur, &cible, &methode, &chemin, corps(), jeton).await
        }
        "flux" => {
            let corps = corps().unwrap_or_default();
            let recevoir = |evenement| {
                dire(evenement);
                Ok(())
            };
            serveur::suivre(client, &texte("serveur"), &texte("chemin"), corps, recevoir)
                .await
                .map(|()| Value::Null)
        }
        "transcrire" => {
            let audio = STANDARD
                .decode(texte("audio"))
                .map_err(|_| "audio expected".to_string())?;
            let nettoyer = demande["nettoyer"] == "1";
            serveur::transcrire(client, &texte("serveur"), audio, texte("langue"), nettoyer)
                .await
                .map(Value::String)
        }
        _ => Err(format!("unknown command: {commande}")),
    }
}

/// The end of a request, as the page expects it.
pub fn fin(id: i32, resultat: Result<Value, String>) -> Value {
    match resultat {
        Ok(valeur) => json!({ "id": id, "ok": valeur }),
        Err(message) => json!({ "id": id, "error": message }),
    }
}

/// The client, which trusts this PEM authority for the panel, if there is one.
pub fn client(autorite: &[u8]) -> Result<Client, String> {
    let mut client = serveur::reglages();
    if !autorite.is_empty() {
        client = client.add_root_certificate(
            reqwest::Certificate::from_pem(autorite).map_err(|e| e.to_string())?,
        );
    }
    client.build().map_err(|e| e.to_string())
}

#[cfg(target_os = "android")]
mod android {
    use super::*;
    use jni::objects::{GlobalRef, JByteArray, JClass, JObject, JString, JValue};
    use jni::sys::jint;
    use jni::{JNIEnv, JavaVM};
    use std::sync::OnceLock;
    use tokio::runtime::Runtime;

    static COEUR: OnceLock<Result<(Runtime, Client), String>> = OnceLock::new();

    fn coeur(autorite: &[u8]) -> Result<(Runtime, Client), String> {
        let taches = tokio::runtime::Builder::new_multi_thread()
            .worker_threads(2)
            .enable_all()
            .build()
            .map_err(|e| e.to_string())?;
        Ok((taches, client(autorite)?))
    }

    /// Gives a message to the page, through `Bridge.answer`.
    fn dire(machine: &JavaVM, pont: &GlobalRef, message: Value) {
        let Ok(mut env) = machine.attach_current_thread() else {
            return;
        };
        if let Ok(texte) = env.new_string(message.to_string()) {
            let _ = env.call_method(
                pont,
                "answer",
                "(Ljava/lang/String;)V",
                &[JValue::Object(&texte)],
            );
        }
        let _ = env.exception_clear();
    }

    /// `Bridge.start(byte[] authority)`: once per process.
    #[no_mangle]
    pub extern "system" fn Java_com_moawee_app_Bridge_start(
        env: JNIEnv,
        _: JClass,
        autorite: JByteArray,
    ) {
        let autorite = env.convert_byte_array(&autorite).unwrap_or_default();
        COEUR.get_or_init(|| coeur(&autorite));
    }

    /// `Bridge.run(int id, String command, String request)`: returns at once, the answer comes by `answer`.
    #[no_mangle]
    pub extern "system" fn Java_com_moawee_app_Bridge_run(
        mut env: JNIEnv,
        pont: JObject,
        id: jint,
        commande: JString,
        demande: JString,
    ) {
        let (Ok(machine), Ok(pont)) = (env.get_java_vm(), env.new_global_ref(&pont)) else {
            return;
        };
        let commande: String = env.get_string(&commande).map(Into::into).unwrap_or_default();
        let demande: String = env.get_string(&demande).map(Into::into).unwrap_or_default();
        let demande: Value = serde_json::from_str(&demande).unwrap_or_default();
        match COEUR.get() {
            Some(Ok((taches, client))) => {
                taches.spawn(async move {
                    let morceau = |m| dire(&machine, &pont, json!({ "id": id, "event": m }));
                    let resultat = repondre(client, &commande, &demande, morceau).await;
                    dire(&machine, &pont, fin(id, resultat));
                });
            }
            rate => {
                let raison = match rate {
                    Some(Err(e)) => e.clone(),
                    _ => "not started".to_string(),
                };
                dire(&machine, &pont, fin(id, Err(raison)));
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};
    use std::net::TcpListener;

    fn faire(commande: &str, demande: Value) -> (Vec<Value>, Value) {
        let mut morceaux = Vec::new();
        let taches = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap();
        let client = client(b"").unwrap();
        let resultat =
            taches.block_on(repondre(&client, commande, &demande, |m| morceaux.push(m)));
        (morceaux, fin(7, resultat))
    }

    #[test]
    fn what_cannot_be_done_is_said() {
        let (_, dit) = faire("dance", json!({}));
        assert_eq!(dit, json!({ "id": 7, "error": "unknown command: dance" }));
        let (_, dit) = faire("transcrire", json!({ "audio": "not base64!" }));
        assert_eq!(dit["error"], "audio expected");
        let (_, dit) = faire("appel", json!({ "serveur": "a b", "cible": "passerelle", "methode": "GET" }));
        assert_eq!(dit["error"], "invalid server address: \"a b\"");
        assert!(client(b"-----BEGIN CERTIFICATE-----\nnothing").is_err());
    }

    /// The gateway's port on this computer is not ours to take: 127.0.0.77 stands for a server.
    #[test]
    fn an_answer_and_its_pieces_come_back() {
        let Ok(porte) = TcpListener::bind("127.0.0.77:8884") else {
            return; // a system without the rest of 127.0.0.0/8
        };
        let serveur = std::thread::spawn(move || {
            for corps in ["{\"status\":\"ok\"}", "data: {\"a\":1}\n\ndata: {\"a\":2}\n\ndata: [DONE]\n\n"] {
                let (mut ligne, _) = porte.accept().unwrap();
                let mut lu = [0; 4096];
                let _ = ligne.read(&mut lu).unwrap();
                write!(ligne, "HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: {}\r\n\r\n{corps}", corps.len()).unwrap();
            }
        });
        let demande = json!({ "serveur": "127.0.0.77", "cible": "passerelle", "methode": "GET", "chemin": "/health" });
        assert_eq!(faire("appel", demande).1, json!({ "id": 7, "ok": { "status": "ok" } }));
        let demande = json!({ "serveur": "127.0.0.77", "chemin": "/v1/pipeline", "corps": {} });
        let (morceaux, dit) = faire("flux", demande);
        assert_eq!(morceaux, [json!({ "a": 1 }), json!({ "a": 2 })]);
        assert_eq!(dit, json!({ "id": 7, "ok": null }));
        serveur.join().unwrap();
    }
}

//! Everything that talks to the MoaWee server. Calls leave from here and not from the page:
//! the gateway refuses requests from a web page (`Origin` header), and the panel's
//! certificate is checked against Windows' authorities, as the browser does.

use std::time::Duration;

use futures_util::StreamExt;
use reqwest::{multipart, Client, Method, RequestBuilder, Response};
use serde_json::Value;

/// The gateway does the work (text, speech); the panel reports status and controls the services.
const PASSERELLE: &str = "http";
const PORT_PASSERELLE: u16 = 8884;
const PORT_PANNEAU: u16 = 8890;

/// A model load, then the reply: the gateway allows up to 300 s.
const DELAI: Duration = Duration::from_secs(320);

pub fn client() -> Client {
    Client::builder()
        .no_proxy() // the server is on the local network
        .connect_timeout(Duration::from_secs(8))
        .read_timeout(DELAI)
        .build()
        .expect("HTTP client")
}

/// Address of a path on the server. `serveur` is a name or an IP address, without "http://".
pub fn adresse(serveur: &str, cible: &str, chemin: &str) -> Result<String, String> {
    let serveur = serveur.trim();
    let nom = !serveur.is_empty()
        && serveur
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_'));
    let ipv6 = serveur
        .strip_prefix('[')
        .and_then(|s| s.strip_suffix(']'))
        .is_some_and(|s| s.parse::<std::net::Ipv6Addr>().is_ok());
    if !nom && !ipv6 {
        return Err(format!("invalid server address: \"{serveur}\""));
    }
    if !chemin.starts_with('/') {
        return Err(format!("invalid path: {chemin}"));
    }
    let (schema, port) = match cible {
        "passerelle" => (PASSERELLE, PORT_PASSERELLE),
        // Over HTTPS, always: it carries the password. On this very computer nothing leaves the
        // machine, and a panel without a certificate answers in HTTP.
        "panneau" if matches!(serveur, "127.0.0.1" | "localhost" | "[::1]") => {
            ("http", PORT_PANNEAU)
        }
        "panneau" => ("https", PORT_PANNEAU),
        _ => return Err(format!("unknown target: {cible}")),
    };
    Ok(format!("{schema}://{serveur}:{port}{chemin}"))
}

/// The reason for a network error, without the library's gibberish.
fn panne(erreur: reqwest::Error) -> String {
    let mut cause: &dyn std::error::Error = &erreur;
    while let Some(suite) = cause.source() {
        cause = suite;
    }
    let hote = erreur
        .url()
        .map(|u| format!("{}:{}", u.host_str().unwrap_or(""), u.port().unwrap_or(0)))
        .unwrap_or_default();
    if erreur.is_timeout() {
        format!("{hote} is not responding")
    } else if erreur.is_connect() {
        format!("{hote} unreachable ({cause})")
    } else {
        format!("connection to {hote} interrupted ({cause})")
    }
}

/// The message of a failed response, in OpenAI format (gateway) or plain (panel).
pub fn message_erreur(code: u16, corps: &str) -> String {
    serde_json::from_str::<Value>(corps)
        .ok()
        .and_then(|v| {
            let e = v.get("error")?;
            e.get("message").unwrap_or(e).as_str().map(str::to_string)
        })
        .unwrap_or_else(|| format!("error {code}"))
}

async fn envoyer(demande: RequestBuilder) -> Result<Response, String> {
    let reponse = demande.send().await.map_err(panne)?;
    let code = reponse.status();
    if code.is_success() {
        return Ok(reponse);
    }
    let corps = reponse.text().await.unwrap_or_default();
    Err(message_erreur(code.as_u16(), &corps))
}

/// A one-shot request, JSON response. `jeton`: the session of a panel protected by a password.
pub async fn appeler(
    client: &Client,
    serveur: &str,
    cible: &str,
    methode: &str,
    chemin: &str,
    corps: Option<Value>,
    jeton: Option<String>,
) -> Result<Value, String> {
    let methode = Method::from_bytes(methode.as_bytes()).map_err(|e| e.to_string())?;
    let mut demande = client.request(methode, adresse(serveur, cible, chemin)?);
    if let Some(corps) = corps {
        demande = demande.json(&corps);
    }
    if let Some(jeton) = jeton {
        demande = demande.bearer_auth(jeton);
    }
    envoyer(demande).await?.json().await.map_err(panne)
}

/// Splits an SSE stream into its data, however the network chunks it.
#[derive(Default)]
pub struct Sse {
    tampon: Vec<u8>,
}

impl Sse {
    pub fn ajouter(&mut self, bloc: &[u8]) -> Vec<String> {
        self.tampon.extend_from_slice(bloc);
        let mut donnees = Vec::new();
        while let Some(fin) = self.tampon.iter().position(|&o| o == b'\n') {
            let ligne: Vec<u8> = self.tampon.drain(..=fin).collect();
            let ligne = String::from_utf8_lossy(&ligne);
            if let Some(donnee) = ligne.trim_end().strip_prefix("data:") {
                donnees.push(donnee.trim_start().to_string());
            }
        }
        donnees
    }
}

/// A request to the gateway whose response arrives in pieces.
pub async fn suivre(
    client: &Client,
    serveur: &str,
    chemin: &str,
    corps: Value,
    mut recevoir: impl FnMut(Value) -> Result<(), String>,
) -> Result<(), String> {
    let url = adresse(serveur, "passerelle", chemin)?;
    let mut flux = envoyer(client.post(url).json(&corps)).await?.bytes_stream();
    let mut sse = Sse::default();
    while let Some(bloc) = flux.next().await {
        for donnee in sse.ajouter(&bloc.map_err(panne)?) {
            if donnee == "[DONE]" {
                return Ok(());
            }
            let Ok(evenement) = serde_json::from_str::<Value>(&donnee) else {
                continue;
            };
            // An error mid-stream: the HTTP status had already been sent.
            if let Some(erreur) = evenement.get("error") {
                return Err(erreur
                    .get("message")
                    .unwrap_or(erreur)
                    .as_str()
                    .unwrap_or("failed")
                    .to_string());
            }
            recevoir(evenement)?;
        }
    }
    Ok(())
}

/// A recording (WAV) turned into text.
pub async fn transcrire(
    client: &Client,
    serveur: &str,
    audio: Vec<u8>,
    langue: String,
    nettoyer: bool,
) -> Result<String, String> {
    let fichier = multipart::Part::bytes(audio)
        .file_name("micro.wav")
        .mime_str("audio/wav")
        .map_err(|e| e.to_string())?;
    let mut formulaire = multipart::Form::new()
        .part("file", fichier)
        .text("language", langue);
    if nettoyer {
        formulaire = formulaire.text("clean", "true");
    }
    let url = adresse(serveur, "passerelle", "/v1/audio/transcriptions")?;
    let reponse: Value = envoyer(client.post(url).multipart(formulaire))
        .await?
        .json()
        .await
        .map_err(panne)?;
    reponse["text"]
        .as_str()
        .map(|t| t.trim().to_string())
        .ok_or_else(|| "response has no text".to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn adresses_des_deux_cibles() {
        assert_eq!(
            adresse(" orangepizero3w.local ", "passerelle", "/v1/models").unwrap(),
            "http://orangepizero3w.local:8884/v1/models"
        );
        assert_eq!(
            adresse("192.168.1.40", "panneau", "/api/etat").unwrap(),
            "https://192.168.1.40:8890/api/etat"
        );
        assert!(adresse("[fe80::1]", "passerelle", "/health").is_ok());
        // In clear on this computer only: anywhere else it would show the password to the network.
        assert_eq!(
            adresse("127.0.0.1", "panneau", "/api/etat").unwrap(),
            "http://127.0.0.1:8890/api/etat"
        );
        for ailleurs in [
            "127.0.0.1.example.com",
            "localhost.example.com",
            "[fe80::1]",
        ] {
            let url = adresse(ailleurs, "panneau", "/").unwrap();
            assert!(url.starts_with("https://"), "{url}");
        }
    }

    #[test]
    fn adresses_refusees() {
        for serveur in [
            "",
            "http://pi.local",
            "pi.local/x",
            "pi.local:80",
            "a@b",
            "a b",
        ] {
            assert!(
                adresse(serveur, "passerelle", "/health").is_err(),
                "{serveur}"
            );
        }
        assert!(adresse("pi.local", "other", "/health").is_err());
        assert!(adresse("pi.local", "panneau", "@elsewhere").is_err());
    }

    #[test]
    fn flux_coupe_n_importe_ou() {
        let mut sse = Sse::default();
        let entier = "data: {\"a\":\"é\"}\r\n\r\n: comment\ndata:[DONE]\n".as_bytes();
        let recu: Vec<String> = entier.chunks(1).flat_map(|o| sse.ajouter(o)).collect();
        assert_eq!(recu, ["{\"a\":\"é\"}", "[DONE]"]);
    }

    #[test]
    fn messages_d_erreur() {
        assert_eq!(
            message_erreur(503, r#"{"error":{"message":"speech: service stopped"}}"#),
            "speech: service stopped"
        );
        assert_eq!(
            message_erreur(403, r#"{"error":"origin refused"}"#),
            "origin refused"
        );
        assert_eq!(message_erreur(502, "<html>"), "error 502");
    }
}

//! Tout ce qui parle au serveur MoaWee. Les appels partent d'ici et non de la page :
//! la passerelle refuse les requêtes d'une page web (en-tête `Origin`), et le certificat
//! du panneau est vérifié avec les autorités de Windows, comme le fait le navigateur.

use std::time::Duration;

use futures_util::StreamExt;
use reqwest::{multipart, Client, Method, RequestBuilder, Response};
use serde_json::Value;

/// La passerelle fait le travail (texte, voix) ; le panneau dit l'état et pilote les services.
const PASSERELLE: &str = "http";
const PORT_PASSERELLE: u16 = 8884;
const PANNEAU: &str = "https";
const PORT_PANNEAU: u16 = 8890;

/// Un chargement de modèle, puis la réponse : la passerelle laisse jusqu'à 300 s.
const DELAI: Duration = Duration::from_secs(320);

pub fn client() -> Client {
    Client::builder()
        .no_proxy() // le serveur est sur le réseau local
        .connect_timeout(Duration::from_secs(8))
        .read_timeout(DELAI)
        .build()
        .expect("client HTTP")
}

/// Adresse d'un chemin du serveur. `serveur` est un nom ou une adresse IP, sans « http:// ».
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
        return Err(format!("adresse du serveur invalide : « {serveur} »"));
    }
    if !chemin.starts_with('/') {
        return Err(format!("chemin invalide : {chemin}"));
    }
    let (schema, port) = match cible {
        "passerelle" => (PASSERELLE, PORT_PASSERELLE),
        "panneau" => (PANNEAU, PORT_PANNEAU),
        _ => return Err(format!("cible inconnue : {cible}")),
    };
    Ok(format!("{schema}://{serveur}:{port}{chemin}"))
}

/// La raison d'une erreur réseau, sans le charabia de la bibliothèque.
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
        format!("{hote} ne répond pas")
    } else if erreur.is_connect() {
        format!("{hote} injoignable ({cause})")
    } else {
        format!("échange interrompu avec {hote} ({cause})")
    }
}

/// Le message d'une réponse en échec, au format OpenAI (passerelle) ou simple (panneau).
pub fn message_erreur(code: u16, corps: &str) -> String {
    serde_json::from_str::<Value>(corps)
        .ok()
        .and_then(|v| {
            let e = v.get("error")?;
            e.get("message").unwrap_or(e).as_str().map(str::to_string)
        })
        .unwrap_or_else(|| format!("erreur {code}"))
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

/// Une demande en une fois, réponse JSON.
pub async fn appeler(
    client: &Client,
    serveur: &str,
    cible: &str,
    methode: &str,
    chemin: &str,
    corps: Option<Value>,
) -> Result<Value, String> {
    let methode = Method::from_bytes(methode.as_bytes()).map_err(|e| e.to_string())?;
    let mut demande = client.request(methode, adresse(serveur, cible, chemin)?);
    if let Some(corps) = corps {
        demande = demande.json(&corps);
    }
    envoyer(demande).await?.json().await.map_err(panne)
}

/// Découpe un flux SSE en ses données, quel que soit le découpage du réseau.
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

/// Une demande à la passerelle dont la réponse arrive par morceaux.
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
            // Une erreur en plein flux : le code HTTP était déjà parti.
            if let Some(erreur) = evenement.get("error") {
                return Err(erreur
                    .get("message")
                    .unwrap_or(erreur)
                    .as_str()
                    .unwrap_or("échec")
                    .to_string());
            }
            recevoir(evenement)?;
        }
    }
    Ok(())
}

/// Un enregistrement (WAV) transformé en texte.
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
        .ok_or_else(|| "réponse sans texte".to_string())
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
        assert!(adresse("pi.local", "autre", "/health").is_err());
        assert!(adresse("pi.local", "panneau", "@ailleurs").is_err());
    }

    #[test]
    fn flux_coupe_n_importe_ou() {
        let mut sse = Sse::default();
        let entier = "data: {\"a\":\"é\"}\r\n\r\n: commentaire\ndata:[DONE]\n".as_bytes();
        let recu: Vec<String> = entier.chunks(1).flat_map(|o| sse.ajouter(o)).collect();
        assert_eq!(recu, ["{\"a\":\"é\"}", "[DONE]"]);
    }

    #[test]
    fn messages_d_erreur() {
        assert_eq!(
            message_erreur(503, r#"{"error":{"message":"voix : service éteint"}}"#),
            "voix : service éteint"
        );
        assert_eq!(
            message_erreur(403, r#"{"error":"origine refusee"}"#),
            "origine refusee"
        );
        assert_eq!(message_erreur(502, "<html>"), "erreur 502");
    }
}

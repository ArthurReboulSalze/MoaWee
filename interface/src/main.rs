//! L'interface MoaWee : un programme de bureau pour piloter et utiliser un serveur MoaWee.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod serveur;

use reqwest::Client;
use serde_json::Value;
use tauri::ipc::{Channel, InvokeBody, Request};
use tauri::State;

#[tauri::command]
async fn appel(
    client: State<'_, Client>,
    serveur: String,
    cible: String,
    methode: String,
    chemin: String,
    corps: Option<Value>,
) -> Result<Value, String> {
    serveur::appeler(&client, &serveur, &cible, &methode, &chemin, corps).await
}

#[tauri::command]
async fn flux(
    client: State<'_, Client>,
    serveur: String,
    chemin: String,
    corps: Value,
    canal: Channel<Value>,
) -> Result<(), String> {
    serveur::suivre(&client, &serveur, &chemin, corps, |evenement| {
        canal.send(evenement).map_err(|e| e.to_string())
    })
    .await
}

/// L'audio arrive tel quel (pas en JSON), les réglages dans les en-têtes.
#[tauri::command]
async fn transcrire(client: State<'_, Client>, request: Request<'_>) -> Result<String, String> {
    let entete = |nom: &str| {
        request
            .headers()
            .get(nom)
            .and_then(|v| v.to_str().ok())
            .unwrap_or_default()
            .to_string()
    };
    let InvokeBody::Raw(audio) = request.body() else {
        return Err("audio attendu".into());
    };
    serveur::transcrire(
        &client,
        &entete("serveur"),
        audio.clone(),
        entete("langue"),
        entete("nettoyer") == "1",
    )
    .await
}

fn main() {
    tauri::Builder::default()
        .manage(serveur::client())
        .invoke_handler(tauri::generate_handler![appel, flux, transcrire])
        .run(tauri::generate_context!())
        .expect("démarrage de MoaWee");
}

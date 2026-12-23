"""HTTPS certificates of MoaWee's administration page, signed by an authority of your own.

    uv run --with cryptography python outils/certificats.py <output folder> <name or IP>...

- The authority (ca.crt, ca.key) is created once, in ~/.moawee/ca. Its key never leaves
  this PC, and goes neither to the machine nor to the repository.
- It can only sign for the names and addresses given when it was created (a name
  constraint): even stolen, it could not imitate another site.
- The page's certificate (panneau.crt, panneau.key) is written in the output folder, to
  copy to the machine. Run the script again to renew it.
"""
import datetime
import ipaddress
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

AUTORITE = Path.home() / ".moawee" / "ca"
MAINTENANT = datetime.datetime.now(datetime.timezone.utc)


def nom_general(valeur):
    try:
        return x509.IPAddress(ipaddress.ip_address(valeur))
    except ValueError:
        return x509.DNSName(valeur)


def contrainte(valeur):
    try:
        return x509.IPAddress(ipaddress.ip_network(f"{valeur}/32"))
    except ValueError:
        return x509.DNSName(valeur)


def ecrire_cle(cle, chemin):
    chemin.write_bytes(cle.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()))


def autorite(noms):
    cle_chemin, cert_chemin = AUTORITE / "ca.key", AUTORITE / "ca.crt"
    if cert_chemin.exists():
        return (serialization.load_pem_private_key(cle_chemin.read_bytes(), None),
                x509.load_pem_x509_certificate(cert_chemin.read_bytes()))
    AUTORITE.mkdir(parents=True, exist_ok=True)
    cle = ec.generate_private_key(ec.SECP256R1())
    nom = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "MoaWee - autorite locale")])
    cert = (x509.CertificateBuilder().subject_name(nom).issuer_name(nom).public_key(cle.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(MAINTENANT - datetime.timedelta(minutes=5))
            .not_valid_after(MAINTENANT + datetime.timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                         data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                         crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.NameConstraints(permitted_subtrees=[contrainte(n) for n in noms],
                                                excluded_subtrees=None), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(cle.public_key()), critical=False)
            .sign(cle, hashes.SHA256()))
    ecrire_cle(cle, cle_chemin)
    cert_chemin.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    print("authority created:", cert_chemin)
    return cle, cert


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    sortie, noms = Path(sys.argv[1]), sys.argv[2:]
    cle_ca, cert_ca = autorite(noms)
    cle = ec.generate_private_key(ec.SECP256R1())
    cert = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, noms[0])]))
            .issuer_name(cert_ca.subject).public_key(cle.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(MAINTENANT - datetime.timedelta(minutes=5))
            .not_valid_after(MAINTENANT + datetime.timedelta(days=825))
            .add_extension(x509.SubjectAlternativeName([nom_general(n) for n in noms]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(cle_ca.public_key()), critical=False)
            .sign(cle_ca, hashes.SHA256()))
    sortie.mkdir(parents=True, exist_ok=True)
    ecrire_cle(cle, sortie / "panneau.key")
    (sortie / "panneau.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM)
                                         + cert_ca.public_bytes(serialization.Encoding.PEM))
    print("certificate of the page:", sortie / "panneau.crt", "valid until", cert.not_valid_after_utc.date())


if __name__ == "__main__":
    main()

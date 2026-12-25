#include <fang_openssl_backend/selection.h>
#if defined(FANG_OPENSSL_ISOLATED)
/* Build-feasibility probe only; not a Rattle FFI or a production TLS driver. */
#include <openssl/crypto.h>
#include <openssl/core_names.h>
#include <openssl/evp.h>
#include <openssl/provider.h>
#include <openssl/ssl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#if OPENSSL_VERSION_MAJOR != 3 || OPENSSL_VERSION_MINOR != 5 || OPENSSL_VERSION_PATCH != 10
#error Expected reviewed OpenSSL 3.5.10 headers
#endif

#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "Provider probe failed at line %d\n", __LINE__); exit(1); } } while (0)

static EVP_PKEY *generate(OSSL_LIB_CTX *libctx, const char *name) {
    EVP_PKEY_CTX *ctx = EVP_PKEY_CTX_new_from_name(libctx, name, "provider=default");
    EVP_PKEY *key = NULL;
    CHECK(ctx && EVP_PKEY_keygen_init(ctx) == 1 && EVP_PKEY_generate(ctx, &key) == 1);
    EVP_PKEY_CTX_free(ctx);
    return key;
}

static void ml_dsa(OSSL_LIB_CTX *libctx) {
    static const unsigned char message[] = "Fang isolated backend feature probe";
    unsigned char public_key[1952], signature[3309];
    size_t public_len = sizeof(public_key), signature_len = sizeof(signature);
    EVP_PKEY *key = generate(libctx, "ML-DSA-65");
    CHECK(EVP_PKEY_get_octet_string_param(key, OSSL_PKEY_PARAM_PUB_KEY,
            public_key, sizeof(public_key), &public_len) == 1 && public_len == sizeof(public_key));
    EVP_SIGNATURE *algorithm = EVP_SIGNATURE_fetch(libctx, "ML-DSA-65", "provider=default");
    EVP_PKEY_CTX *sign = EVP_PKEY_CTX_new_from_pkey(libctx, key, "provider=default");
    EVP_PKEY_CTX *verify = EVP_PKEY_CTX_new_from_pkey(libctx, key, "provider=default");
    CHECK(algorithm && sign && verify);
    CHECK(EVP_PKEY_sign_message_init(sign, algorithm, NULL) == 1);
    CHECK(EVP_PKEY_sign(sign, signature, &signature_len, message, sizeof(message)-1) == 1 &&
          signature_len == sizeof(signature));
    CHECK(EVP_PKEY_verify_message_init(verify, algorithm, NULL) == 1);
    CHECK(EVP_PKEY_verify(verify, signature, signature_len, message, sizeof(message)-1) == 1);
    signature[0] ^= 1;
    CHECK(EVP_PKEY_verify_message_init(verify, algorithm, NULL) == 1);
    CHECK(EVP_PKEY_verify(verify, signature, signature_len, message, sizeof(message)-1) == 0);
    printf("ML-DSA-65 feature: public=%zu signature=%zu; actual sign, verify and modified signature rejection\n",
           public_len, signature_len);
    EVP_PKEY_CTX_free(verify);
    EVP_PKEY_CTX_free(sign);
    EVP_SIGNATURE_free(algorithm);
    EVP_PKEY_free(key);
}

static void ml_kem(OSSL_LIB_CTX *libctx) {
    unsigned char ciphertext[1088], secret[32], recovered[32];
    size_t ciphertext_len=sizeof(ciphertext), secret_len=sizeof(secret), recovered_len=sizeof(recovered);
    EVP_PKEY *key=generate(libctx, "ML-KEM-768");
    EVP_PKEY_CTX *enc=EVP_PKEY_CTX_new_from_pkey(libctx,key,"provider=default");
    EVP_PKEY_CTX *dec=EVP_PKEY_CTX_new_from_pkey(libctx,key,"provider=default");
    CHECK(enc && dec);
    CHECK(EVP_PKEY_encapsulate_init(enc,NULL)==1);
    CHECK(EVP_PKEY_encapsulate(enc,ciphertext,&ciphertext_len,secret,&secret_len)==1);
    CHECK(ciphertext_len==sizeof(ciphertext) && secret_len==sizeof(secret));
    CHECK(EVP_PKEY_decapsulate_init(dec,NULL)==1);
    CHECK(EVP_PKEY_decapsulate(dec,recovered,&recovered_len,ciphertext,ciphertext_len)==1);
    CHECK(recovered_len==sizeof(recovered) && CRYPTO_memcmp(secret,recovered,sizeof(secret))==0);
    printf("ML-KEM-768 feature: ciphertext=%zu shared secret=%zu (bytes not logged); actual encapsulate/decapsulate\n",
           ciphertext_len, secret_len);
    OPENSSL_cleanse(secret,sizeof(secret));
    OPENSSL_cleanse(recovered,sizeof(recovered));
    EVP_PKEY_CTX_free(enc);
    EVP_PKEY_CTX_free(dec);
    EVP_PKEY_free(key);
}

static SSL_CTX *context(OSSL_LIB_CTX *libctx, const SSL_METHOD *method, const char *group) {
    SSL_CTX *ctx=SSL_CTX_new_ex(libctx,"provider=default",method);
    CHECK(ctx && SSL_CTX_set_min_proto_version(ctx,TLS1_3_VERSION)==1 &&
          SSL_CTX_set_max_proto_version(ctx,TLS1_3_VERSION)==1 &&
          SSL_CTX_set1_groups_list(ctx,group)==1);
    SSL_CTX_set_session_cache_mode(ctx,SSL_SESS_CACHE_OFF);
    CHECK(SSL_CTX_set_max_early_data(ctx,0)==1);
    return ctx;
}

/* Return 1 only for actual verified hybrid agreement, -1 for a fatal
 * handshake refusal, 0 for no progress within the finite fixture bound. */
static int handshake(OSSL_LIB_CTX *libctx,const char *cert,const char *key,
                     const char *ca,const char *client_group,const char *identity) {
    SSL_CTX *server_ctx=context(libctx,TLS_server_method(),"X25519MLKEM768");
    SSL_CTX *client_ctx=context(libctx,TLS_client_method(),client_group);
    CHECK(SSL_CTX_set_num_tickets(server_ctx,0)==1);
    CHECK(SSL_CTX_use_certificate_chain_file(server_ctx,cert)==1 &&
          SSL_CTX_use_PrivateKey_file(server_ctx,key,SSL_FILETYPE_PEM)==1 &&
          SSL_CTX_check_private_key(server_ctx)==1 &&
          SSL_CTX_load_verify_locations(client_ctx,ca,NULL)==1);
    SSL_CTX_set_verify(client_ctx,SSL_VERIFY_PEER,NULL);
    SSL *server=SSL_new(server_ctx), *client=SSL_new(client_ctx);
    CHECK(server && client && SSL_set1_host(client,identity)==1 &&
          SSL_set_tlsext_host_name(client,identity)==1);
    BIO *cb=NULL,*sb=NULL;
    CHECK(BIO_new_bio_pair(&cb,0,&sb,0)==1);
    SSL_set_bio(client,cb,cb);
    SSL_set_bio(server,sb,sb);
    SSL_set_connect_state(client);
    SSL_set_accept_state(server);
    int result=0;
    for (unsigned i=0;i<64;i++) {
        SSL *pair[2]={client,server};
        for (size_t j=0;j<2;j++) {
            SSL *s=pair[j];
            if (SSL_is_init_finished(s)) continue;
            int rc=SSL_do_handshake(s);
            if (rc!=1) {
                int err=SSL_get_error(s,rc);
                if (err!=SSL_ERROR_WANT_READ && err!=SSL_ERROR_WANT_WRITE) {
                    result=-1; goto done;
                }
            }
        }
        if (SSL_is_init_finished(client)&&SSL_is_init_finished(server)) {
            const char *cg=SSL_get0_group_name(client),*sg=SSL_get0_group_name(server);
            CHECK(SSL_version(client)==TLS1_3_VERSION && SSL_version(server)==TLS1_3_VERSION &&
                  cg && sg && strcmp(cg,"X25519MLKEM768")==0 && strcmp(sg,cg)==0 &&
                  SSL_get_verify_result(client)==X509_V_OK && SSL_get0_peer_certificate(client)!=NULL &&
                  !SSL_session_reused(client) && !SSL_session_reused(server));
            printf("TLS fixture negotiated: %s, fresh TLS 1.3, expected identity verified\n",cg);
            result=1; break;
        }
    }
done:
    SSL_free(client);
    SSL_free(server);
    SSL_CTX_free(client_ctx);
    SSL_CTX_free(server_ctx);
    return result;
}

static void no_shared_crypto(void) {
    FILE *f=fopen("/proc/self/maps","r");
    CHECK(f);
    char line[4096];
    while (fgets(line,sizeof(line),f)) {
        CHECK(!strstr(line,"libssl.so") && !strstr(line,"libcrypto.so"));
    }
    CHECK(!ferror(f));
    fclose(f);
}
int main(int argc,char **argv) {
    CHECK(argc==4);
    CHECK(OPENSSL_version_major()==3 && OPENSSL_version_minor()==5 && OPENSSL_version_patch()==10 &&
          OpenSSL_version_num()==OPENSSL_VERSION_NUMBER);
    printf("OpenSSL private linked runtime: %s\n",OpenSSL_version(OPENSSL_VERSION));
    no_shared_crypto();
    OSSL_LIB_CTX *libctx=OSSL_LIB_CTX_new();
    CHECK(libctx);
    OSSL_PROVIDER *provider=OSSL_PROVIDER_load(libctx,"default");
    CHECK(provider);
    ml_dsa(libctx);
    ml_kem(libctx);
    CHECK(handshake(libctx,argv[1],argv[2],argv[3],"X25519MLKEM768","localhost")==1);
    CHECK(handshake(libctx,argv[1],argv[2],argv[3],"X25519","localhost")==-1);
    CHECK(handshake(libctx,argv[1],argv[2],argv[3],"X25519MLKEM768","wrong.invalid")==-1);
    no_shared_crypto();
    puts("Classical-only peer and wrong identity refused; no shared libssl/libcrypto mapping");
    OSSL_PROVIDER_unload(provider);
    OSSL_LIB_CTX_free(libctx);
    return 0;
}

#else
/* The reviewed system reference is OpenSSL 3.0.13, not a PQ backend.
   Assert actual capability absence rather than performing classical fallback. */
#include <openssl/evp.h>
#include <openssl/crypto.h>
#include <stdio.h>
int main(void) {
    if (OpenSSL_version_num() != OPENSSL_VERSION_NUMBER ||
        OPENSSL_VERSION_MAJOR != 3 || OPENSSL_VERSION_MINOR != 0 ||
        OPENSSL_VERSION_PATCH != 13) return 1;
    EVP_PKEY_CTX *signature = EVP_PKEY_CTX_new_from_name(NULL, "ML-DSA-65", NULL);
    EVP_PKEY_CTX *kem = EVP_PKEY_CTX_new_from_name(NULL, "ML-KEM-768", NULL);
    if (signature || kem) {
        EVP_PKEY_CTX_free(signature);
        EVP_PKEY_CTX_free(kem);
        return 1;
    }
    puts("System 3.0.13: ML-DSA-65 and ML-KEM-768 unavailable; no fallback performed");
    return 0;
}
#endif

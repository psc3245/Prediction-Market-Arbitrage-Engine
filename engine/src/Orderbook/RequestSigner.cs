using System.Text;
using Org.BouncyCastle.Crypto.Parameters;
using Org.BouncyCastle.Crypto.Signers;

namespace Orderbook;

public class RequestSigner
{
    private Ed25519PrivateKeyParameters _privateKey;

    public RequestSigner(Ed25519PrivateKeyParameters privateKey)
    {
        this._privateKey = privateKey;
    }

    // Both platforms sign timestamp + method + path, and want the signature as Base64
    public string Sign(long timestampMs, string method, string path)
    {
        byte[] messageBytes = Encoding.UTF8.GetBytes(timestampMs + method + path);

        var signer = new Ed25519Signer();
        signer.Init(true, _privateKey);
        signer.BlockUpdate(messageBytes, 0, messageBytes.Length);

        return Convert.ToBase64String(signer.GenerateSignature());
    }
}

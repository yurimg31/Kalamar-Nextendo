"""Single player login against the Splatoon 3 tenant from the local diagnostic."""
import ipaddress
import sys
from pathlib import Path

from login import LoginError, SPLATOON3_NPLN_HOST, check_network_config

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vendor"))
import grpc
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

TENANT = "t-dce9377b-lp1"
METHOD = "/nn.npln.auth.v1.Auth/IssuePrearrangedUserToken"


def message_types():
    # Wire fields of Auth.IssuePrearrangedUserToken. Index zero denotes the player's first slot.
    file = descriptor_pb2.FileDescriptorProto(name="account_test.proto", package="test", syntax="proto3")
    f = descriptor_pb2.FieldDescriptorProto
    def message(name, fields):
        msg = file.message_type.add(name=name)
        for number, field_name, kind, subtype in fields:
            field = msg.field.add(name=field_name, number=number, type=kind, label=f.LABEL_OPTIONAL)
            if subtype:
                field.type_name = ".test." + subtype
    message("External", [(1, "nsa_id_token", f.TYPE_STRING, None)])
    message("Request", [(1, "tenant", f.TYPE_STRING, None), (2, "user_index", f.TYPE_INT32, None),
                        (3, "external_id_token", f.TYPE_MESSAGE, "External")])
    message("Token", [(1, "user", f.TYPE_STRING, None), (2, "access_token", f.TYPE_STRING, None)])
    message("Response", [(2, "token", f.TYPE_MESSAGE, "Token")])
    pool = descriptor_pool.DescriptorPool()
    pool.Add(file)
    return [message_factory.GetMessageClass(pool.FindMessageTypeByName("test." + n)) for n in ("Request", "Response")]


def tenant_endpoint(config):
    host, tls = check_network_config(config)
    try:
        public_ip = ipaddress.ip_address(host).is_global
    except ValueError:
        public_ip = False
    if not public_ip and host.lower() != "nextendo.network" and not host.lower().endswith(".nextendo.network"):
        raise LoginError("O destino informado não pertence ao domínio Nextendo configurado para o teste.")
    return host, tls


def tenant_channel(config):
    host, _ = tenant_endpoint(config)
    credentials = grpc.ssl_channel_credentials(config["ca_pem"].encode("ascii"))
    # Connect to the provider's address, authenticate the original tenant's DNS name and negotiate h2.
    options = [("grpc.ssl_target_name_override", SPLATOON3_NPLN_HOST),
               ("grpc.default_authority", SPLATOON3_NPLN_HOST), ("grpc.enable_http_proxy", 0),
               ("grpc.enable_retries", 0), ("grpc.max_receive_message_length", 65536)]
    return grpc.secure_channel(host + ":443", credentials, options=options)


def test_player_login(config, jwt):
    request_cls, response_cls = message_types()
    request = request_cls(tenant="tenants/" + TENANT)
    request.external_id_token.nsa_id_token = jwt.decode("ascii")
    with tenant_channel(config) as channel:
        login = channel.unary_unary(METHOD, request_serializer=request_cls.SerializeToString,
                                    response_deserializer=response_cls.FromString)
        try:
            reply = login(request, metadata=(("npln-tenant-id", TENANT),), timeout=15)
        except grpc.RpcError as error:
            # Provider diagnostics may echo a credential. Record only the standardized gRPC status.
            raise LoginError(f"Login gRPC do jogador: {error.code().name}.") from None
        prefix = "tenants/" + TENANT + "/users/"
        user_id = reply.token.user.removeprefix(prefix)
        if (not reply.token.access_token or user_id == reply.token.user or not user_id
                or "/" in user_id or any(c.isspace() for c in user_id)):
            raise LoginError("O serviço gRPC respondeu sem uma sessão identificável para este tenant.")
    print("O serviço gRPC da Nextendo emitiu um token de sessão do jogador para o tenant de Splatoon 3.")
